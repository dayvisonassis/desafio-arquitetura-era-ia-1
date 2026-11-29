"""Fixtures da suíte de caracterização da v1.

Pré-requisitos: compose no ar (`docker compose up -d --build --wait`, com o `.env`
copiado de `.env.example`). Comando único, na raiz do repositório:

    python -m pip install -r tests/requirements.txt && python -m pytest tests/characterization -q

A suíte fala só com a borda (HELPDESK_URL) e, apenas para `POST /admin/reset`,
com o provedor (PROVIDER_URL).
"""
import json
import os
from pathlib import Path

import httpx
import pytest

HELPDESK_URL = os.environ.get("HELPDESK_URL", "http://localhost:8000")
PROVIDER_URL = os.environ.get("PROVIDER_URL", "http://localhost:8090")

HERE = Path(__file__).parent
TICKETS_PATH = HERE / ".." / ".." / "data" / "tickets.jsonl"
EXPECTED_DIR = HERE / "expected"


@pytest.fixture(scope="session", autouse=True)
def reset_provider():
    """Zera o estado do provedor simulado uma vez, antes de qualquer teste."""
    r = httpx.post(f"{PROVIDER_URL}/admin/reset", timeout=60)
    assert r.status_code == 200, f"reset do provedor falhou: {r.status_code} {r.text}"


@pytest.fixture(scope="session")
def client():
    """Cliente HTTP apontado para a borda (nginx)."""
    with httpx.Client(base_url=HELPDESK_URL, timeout=60) as c:
        yield c


@pytest.fixture(scope="session")
def ticket_text():
    """Devolve uma função `ticket_id -> texto` lida de data/tickets.jsonl."""
    texts = {}
    with open(TICKETS_PATH, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                row = json.loads(line)
                texts[row["id"]] = row["text"]

    def get(ticket_id: str) -> str:
        return texts[ticket_id]

    return get


@pytest.fixture(scope="session")
def expected():
    """Devolve uma função `nome -> dict` lida de expected/<nome>.json."""

    def load(name: str) -> dict:
        with open(EXPECTED_DIR / f"{name}.json", encoding="utf-8") as f:
            return json.load(f)

    return load


@pytest.fixture(scope="session")
def example_ticket():
    """Ticket de exemplo do enunciado, usado nos casos `example` de F1, F2 e F4."""
    return {
        "ticket_id": "TK-00042",
        "text": "Meu pedido #481516 não chegou e já passou do prazo, urgente",
    }
