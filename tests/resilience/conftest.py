"""Fixtures da suíte de resiliência: provider simulado, gateway e borda, todos pelo compose em execução."""

import json
import os
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

HELPDESK_URL = os.environ.get("HELPDESK_URL", "http://localhost:8000")
PROVIDER_URL = os.environ.get("PROVIDER_URL", "http://localhost:8090")
GATEWAY_URL = os.environ.get("GATEWAY_URL", "http://localhost:4000")
APP_KEY = os.environ.get("HELPDESK_GATEWAY_KEY", "sk-helpdesk-app-0001")
MASTER_KEY = os.environ.get("LITELLM_MASTER_KEY", "sk-gateway-master-0001")
BUDGET_KEY = os.environ.get("GOVERNANCE_BUDGET_KEY", "sk-demo-budget-0001")
RPM_KEY = os.environ.get("GOVERNANCE_RPM_KEY", "sk-demo-rpm-0001")
# O provider simulado e o gateway (uvicorn) fecham conexões ociosas após 5 s; o httpx reaproveitaria um socket
# prestes a fechar ("Server disconnected without sending a response"). Expirar o keep-alive bem antes evita a corrida.
SHORT_KEEPALIVE = httpx.Limits(keepalive_expiry=1)
COMPOSE_FILE = Path(__file__).resolve().parents[2] / "compose.yaml"


def pytest_configure(config):
    config.addinivalue_line("markers", "slow: teste de vários minutos (relatório do mês), fora da rodada rápida")


@pytest.fixture
def access():
    """URL do gateway e as chaves usadas pelos testes (aplicação, mestra, orçamento e limite de requisições)."""
    return SimpleNamespace(url=GATEWAY_URL, app=APP_KEY, master=MASTER_KEY, budget=BUDGET_KEY, rpm=RPM_KEY)


def _run_in_app_container(code: str) -> tuple[dict, str]:
    result = subprocess.run(
        ["docker", "compose", "-f", str(COMPOSE_FILE), "exec", "-T", "app", "python", "-"],
        input=code,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1]), result.stderr


@pytest.fixture
def run_in_container():
    """Devolve `run(code)`: roda `code` no contêiner do `app` (via stdin) e devolve o JSON da última linha impressa."""
    return lambda code: _run_in_app_container(code)[0]


@pytest.fixture
def run_in_container_logged():
    """Como `run_in_container`, mas `run(code)` devolve `(json, stderr)`: o stderr é onde saem os logs da aplicação."""
    return _run_in_app_container


class Provider:
    """Cliente do /admin do provider simulado."""

    def __init__(self) -> None:
        self._client = httpx.Client(base_url=PROVIDER_URL, timeout=30, limits=SHORT_KEEPALIVE)

    def fail(self, provider: str, model: str | None, mode: str) -> None:
        body: dict = {"provider": provider, "mode": mode}
        if model is not None:
            body["model"] = model
        self._client.post("/admin/failures", json=body).raise_for_status()

    def calls(self, last: int = 200) -> list[dict]:
        """Chamadas registradas, da mais antiga para a mais recente."""
        response = self._client.get("/admin/calls", params={"last": last})
        response.raise_for_status()
        return list(reversed(response.json()))

    def reset(self) -> None:
        self._client.post("/admin/reset").raise_for_status()

    def close(self) -> None:
        self._client.close()


@pytest.fixture
def provider():
    """Provider limpo no início e de volta ao normal no fim, mesmo se o teste falhar."""
    client = Provider()
    client.reset()
    try:
        yield client
    finally:
        client.reset()
        client.close()


@pytest.fixture
def gateway():
    """Devolve `call(key, model, task, text)`: chat completion no gateway, resposta httpx."""
    client = httpx.Client(base_url=GATEWAY_URL, timeout=60, limits=SHORT_KEEPALIVE)

    def call(
        key: str = APP_KEY,
        model: str = "helpdesk-classify",
        task: str = "classify",
        text: str = "Meu pedido não chegou",
    ) -> httpx.Response:
        return client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={
                "model": model,
                "max_tokens": 2000,
                "messages": [{"role": "user", "content": f"TASK: {task}\n{text}"}],
            },
        )

    try:
        yield call
    finally:
        client.close()


@pytest.fixture
def edge():
    """Cliente da borda (localhost:8000), por onde o corretor acessa a aplicação."""
    with httpx.Client(base_url=HELPDESK_URL, timeout=60) as client:
        yield client


class StreamResult:
    """Resposta de uma rota que pode ser stream SSE: status, headers e os eventos com o instante de chegada."""

    def __init__(self, status_code: int, headers: httpx.Headers) -> None:
        self.status_code = status_code
        self.headers = headers
        self.events: list[tuple[str, dict, float]] = []  # (nome, dados, segundos desde o envio)
        self.total = 0.0

    @property
    def chunks(self) -> list[str]:
        return [data["chunk"] for name, data, _ in self.events if name == "message"]

    @property
    def text(self) -> str:
        return "".join(self.chunks)

    @property
    def first_chunk_at(self) -> float:
        for name, _, at in self.events:
            if name == "message":
                return at
        raise AssertionError(f"o stream não trouxe nenhum trecho (eventos: {self.names()})")

    def names(self) -> list[str]:
        return [name for name, _, _ in self.events]


@pytest.fixture
def read_stream(edge):
    """Devolve `read(path, body)`: POST pela borda lendo o SSE linha a linha, com o instante de cada evento."""

    def read(path: str, body: dict) -> StreamResult:
        started = time.monotonic()
        with edge.stream("POST", path, json=body) as response:
            result = StreamResult(response.status_code, response.headers)
            name = "message"
            for line in response.iter_lines():
                if line.startswith("event:"):
                    name = line[len("event:"):].strip()
                elif line.startswith("data:"):
                    data = json.loads(line[len("data:"):].strip())
                    result.events.append((name, data, time.monotonic() - started))
                    name = "message"
        result.total = time.monotonic() - started
        return result

    return read


class JobOutcome:
    """Fim de um pedido de relatório: `done` (com o relatório) ou `failed` (com o motivo), os estados vistos e o tempo."""

    def __init__(self, state: str, payload: dict, seen: list[str], elapsed: float) -> None:
        self.state = state
        self.payload = payload  # relatório (done) ou corpo do status (failed)
        self.seen = seen  # `state` de cada resposta 200 do status, na ordem
        self.elapsed = elapsed


class Reports:
    """Cliente da F3 assíncrona pela borda."""

    def __init__(self, edge: httpx.Client) -> None:
        self._edge = edge
        self._submitted: list[str] = []

    def submit(self, period: dict) -> httpx.Response:
        response = self._edge.post("/reports/topics", json=period)
        if response.status_code == 202:
            self._submitted.append(response.headers["location"])
        return response

    def drain(self) -> None:
        """Espera os pedidos enfileirados terminarem (o trabalhador é um só): nenhum teste deixa relatório rodando."""
        for status_url in self._submitted:
            self.wait(status_url, timeout=120)

    def wait(
        self, status_url: str, timeout: float = 120, since: float | None = None, interval: float = 0.5
    ) -> JobOutcome:
        """Consulta o status até `303` (lê o relatório) ou `failed`; falha o teste se passar do prazo."""
        started = since if since is not None else time.monotonic()
        seen: list[str] = []
        while time.monotonic() - started < timeout:
            status = self._edge.get(status_url)
            if status.status_code == 303:
                result = self._edge.get(status.headers["location"])
                assert result.status_code == 200, result.text
                return JobOutcome("done", result.json(), seen, time.monotonic() - started)
            assert status.status_code == 200, status.text
            body = status.json()
            seen.append(body["state"])
            if body["state"] == "failed":
                return JobOutcome("failed", body, seen, time.monotonic() - started)
            time.sleep(interval)
        raise AssertionError(f"o pedido {status_url} não terminou em {timeout} s (estados vistos: {seen[-3:]})")

    def run(self, period: dict, timeout: float = 120) -> JobOutcome:
        started = time.monotonic()
        response = self.submit(period)
        assert response.status_code == 202, response.text
        return self.wait(response.headers["location"], timeout, since=started)


@pytest.fixture
def reports(edge):
    client = Reports(edge)
    try:
        yield client
    finally:
        client.drain()
