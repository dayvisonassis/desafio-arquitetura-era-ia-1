"""Caracterização de F3 (POST /reports/topics): fixa o comportamento atual da v1."""


def test_topics_one_day(client, expected):
    r = client.post("/reports/topics", json={"start": "2026-08-01", "end": "2026-08-01"})
    assert r.status_code == 200
    body = r.json()
    assert body == expected("topics_2026-08-01_2026-08-01")
    assert sum(t["count"] for t in body["topics"]) == body["total_tickets"] == 137


def test_topics_two_days(client, expected):
    r = client.post("/reports/topics", json={"start": "2026-08-01", "end": "2026-08-02"})
    assert r.status_code == 200
    body = r.json()
    assert body == expected("topics_2026-08-01_2026-08-02")
    topics = body["topics"]
    assert sum(t["count"] for t in topics) == body["total_tickets"] == 274
    assert all(len(t["examples"]) <= 3 for t in topics)
    assert topics == sorted(topics, key=lambda t: (-t["count"], t["topic"]))


def test_topics_empty_period(client):
    r = client.post("/reports/topics", json={"start": "2026-09-01", "end": "2026-09-30"})
    assert r.status_code == 200
    assert r.json() == {"start": "2026-09-01", "end": "2026-09-30", "total_tickets": 0, "topics": []}


def test_topics_start_after_end(client):
    r = client.post("/reports/topics", json={"start": "2026-08-31", "end": "2026-08-01"})
    assert r.status_code == 422
    assert r.json() == {"detail": "A data inicial é posterior à data final"}


def test_topics_invalid_date_format(client):
    r = client.post("/reports/topics", json={"start": "ontem", "end": "2026-08-01"})
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert detail[0]["type"] == "date_from_datetime_parsing"
    assert detail[0]["loc"] == ["body", "start"]
