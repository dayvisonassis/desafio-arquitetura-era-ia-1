"""Caracterização de F3 (POST /reports/topics): Asynchronous Request-Reply; o relatório final é o mesmo da v1."""
import time


def request_report(client, period: dict) -> dict:
    """POST do pedido, consulta do status até o 303 (no máximo 120 s) e leitura do relatório."""
    r = client.post("/reports/topics", json=period)
    assert r.status_code == 202
    assert r.content == b""
    status_url = r.headers["location"]
    assert status_url.startswith("/reports/topics/status/")
    assert r.headers["retry-after"] == "5"
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        status = client.get(status_url)
        if status.status_code == 303:
            result_url = status.headers["location"]
            assert result_url == "/reports/topics/" + status_url.rsplit("/", 1)[1]
            result = client.get(result_url)
            assert result.status_code == 200
            return result.json()
        assert status.status_code == 200, status.text
        assert status.json()["state"] in ("pending", "running"), status.text
        time.sleep(0.5)
    raise AssertionError("o relatório não ficou pronto em 120 s")


def test_topics_one_day(client, expected):
    body = request_report(client, {"start": "2026-08-01", "end": "2026-08-01"})
    assert body == expected("topics_2026-08-01_2026-08-01")
    assert sum(t["count"] for t in body["topics"]) == body["total_tickets"] == 137


def test_topics_two_days(client, expected):
    body = request_report(client, {"start": "2026-08-01", "end": "2026-08-02"})
    assert body == expected("topics_2026-08-01_2026-08-02")
    topics = body["topics"]
    assert sum(t["count"] for t in topics) == body["total_tickets"] == 274
    assert all(len(t["examples"]) <= 3 for t in topics)
    assert topics == sorted(topics, key=lambda t: (-t["count"], t["topic"]))


def test_topics_empty_period(client):
    body = request_report(client, {"start": "2026-09-01", "end": "2026-09-30"})
    assert body == {"start": "2026-09-01", "end": "2026-09-30", "total_tickets": 0, "topics": []}


def test_topics_start_after_end(client):
    r = client.post("/reports/topics", json={"start": "2026-08-31", "end": "2026-08-01"})
    assert r.status_code == 422
    assert r.json() == {"detail": "A data inicial é posterior à data final"}


def test_topics_invalid_date_format(client):
    r = client.post("/reports/topics", json={"start": "ontem", "end": "2026-08-01"})
    assert r.status_code == 422
    assert [(e["type"], e["loc"]) for e in r.json()["detail"]] == [
        ("date_from_datetime_parsing", ["body", "start"])
    ]
