"""Fixtures da suíte de resiliência: provider simulado, gateway e borda, todos pelo compose em execução."""

import os

import httpx
import pytest

HELPDESK_URL = os.environ.get("HELPDESK_URL", "http://localhost:8000")
PROVIDER_URL = os.environ.get("PROVIDER_URL", "http://localhost:8090")
GATEWAY_URL = os.environ.get("GATEWAY_URL", "http://localhost:4000")
APP_KEY = os.environ.get("HELPDESK_GATEWAY_KEY", "sk-helpdesk-app-0001")


class Provider:
    """Cliente do /admin do provider simulado."""

    def __init__(self) -> None:
        self._client = httpx.Client(base_url=PROVIDER_URL, timeout=30)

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
    """Devolve `call(key, model, task, text, timeout)`: chat completion no gateway, resposta httpx."""
    client = httpx.Client(base_url=GATEWAY_URL, timeout=60)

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
