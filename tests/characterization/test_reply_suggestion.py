"""Caracterização de F2 (POST /tickets/reply-suggestion): stream SSE com os trechos e o evento final."""
import json


def parse_sse(text: str) -> list[tuple[str, dict]]:
    """Eventos do stream como (nome, dados); `message` quando não há linha `event:`."""
    events = []
    for block in text.split("\n\n"):
        name, data = "message", None
        for line in block.splitlines():
            if line.startswith("event:"):
                name = line[len("event:"):].strip()
            elif line.startswith("data:"):
                data = json.loads(line[len("data:"):].strip())
        if data is not None:
            events.append((name, data))
    return events


def test_reply_suggestion_example(client, example_ticket, expected):
    r = client.post("/tickets/reply-suggestion", json=example_ticket)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(r.text)
    assert "error" not in [name for name, _ in events]
    assert events[-1] == ("end", {"ticket_id": "TK-00042"})
    chunks = [data["chunk"] for name, data in events[:-1] if name == "message"]
    assert len(chunks) == len(events) - 1
    assert "".join(chunks) == expected("reply_suggestion_example")["suggestion"]


def test_reply_suggestion_empty_ticket_id(client):
    r = client.post("/tickets/reply-suggestion", json={"ticket_id": "", "text": "x"})
    assert r.status_code == 422
    assert [(e["type"], e["loc"]) for e in r.json()["detail"]] == [
        ("string_too_short", ["body", "ticket_id"])
    ]
