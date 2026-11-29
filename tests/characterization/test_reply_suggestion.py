"""Caracterização de F2 (POST /tickets/reply-suggestion): fixa o comportamento atual da v1."""


def test_reply_suggestion_example(client, example_ticket, expected):
    r = client.post("/tickets/reply-suggestion", json=example_ticket)
    assert r.status_code == 200
    assert r.json() == expected("reply_suggestion_example")


def test_reply_suggestion_empty_ticket_id(client):
    r = client.post("/tickets/reply-suggestion", json={"ticket_id": "", "text": "x"})
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert detail[0]["type"] == "string_too_short"
    assert detail[0]["loc"] == ["body", "ticket_id"]
