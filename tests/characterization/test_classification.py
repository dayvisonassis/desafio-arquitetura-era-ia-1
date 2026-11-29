"""Caracterização de F1 (POST /tickets/classification): fixa o comportamento atual da v1."""
import pytest

EXAMPLE_TEXT = "Meu pedido #481516 não chegou e já passou do prazo, urgente"

CASES = [
    ("example", "TK-00042", "delivery", "high"),
    ("TK-00009", "TK-00009", "delivery", "high"),
    ("TK-00103", "TK-00103", "exchange_return", "low"),
    ("TK-00003", "TK-00003", "other", "medium"),
    ("TK-00023", "TK-00023", "payment", "high"),
    ("TK-00020", "TK-00020", "payment", "medium"),
    ("TK-00030", "TK-00030", "product_defect", "low"),
]


@pytest.mark.parametrize(
    "case, ticket_id, category, priority", CASES, ids=[c[0] for c in CASES]
)
def test_classification(client, ticket_text, case, ticket_id, category, priority):
    text = EXAMPLE_TEXT if case == "example" else ticket_text(ticket_id)
    r = client.post("/tickets/classification", json={"ticket_id": ticket_id, "text": text})
    assert r.status_code == 200
    assert r.json() == {"ticket_id": ticket_id, "category": category, "priority": priority}


def test_classification_empty_text(client):
    r = client.post("/tickets/classification", json={"ticket_id": "TK-1", "text": ""})
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert detail[0]["type"] == "string_too_short"
    assert detail[0]["loc"] == ["body", "text"]
