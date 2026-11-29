"""Caracterização de F4 (POST /tickets/extraction): fixa o comportamento atual da v1."""
import pytest

EXAMPLE_TEXT = "Meu pedido #481516 não chegou e já passou do prazo, urgente"

CASES = [
    ("example", "TK-00042", "#481516", None),
    ("TK-00001", "TK-00001", None, None),
    ("TK-00007", "TK-00007", None, "notebook 14 polegadas"),
    ("TK-00002", "TK-00002", "#605065", None),
    ("TK-00030", "TK-00030", "#687783", "cortina blackout"),
    ("TK-00036", "TK-00036", "#389511", "tapete de yoga"),
]


@pytest.mark.parametrize(
    "case, ticket_id, order_number, product", CASES, ids=[c[0] for c in CASES]
)
def test_extraction(client, ticket_text, case, ticket_id, order_number, product):
    text = EXAMPLE_TEXT if case == "example" else ticket_text(ticket_id)
    r = client.post("/tickets/extraction", json={"ticket_id": ticket_id, "text": text})
    assert r.status_code == 200
    assert r.json() == {"ticket_id": ticket_id, "order_number": order_number, "product": product}


def test_extraction_missing_ticket_id(client):
    r = client.post("/tickets/extraction", json={"text": "sem id"})
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert detail[0]["type"] == "missing"
    assert detail[0]["loc"] == ["body", "ticket_id"]
