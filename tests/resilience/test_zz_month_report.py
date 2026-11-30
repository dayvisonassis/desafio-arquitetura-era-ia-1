"""Relatório do mês inteiro (5000 tickets) pela borda. Lento (~6 min): `-m slow`; o nome o deixa por último."""

import time

import pytest

MONTH = {"start": "2026-08-01", "end": "2026-08-31"}


@pytest.mark.slow
def test_month_report_completes(provider, edge, reports):
    started = time.monotonic()
    response = reports.submit(MONTH)
    assert response.status_code == 202
    assert time.monotonic() - started < 1
    status_url = response.headers["location"]

    # Durante a espera o status responde sempre 200 (pending/running) ou 303; nunca 404, 5xx ou 504 da borda.
    result_url = None
    while time.monotonic() - started < 15 * 60:
        status = edge.get(status_url)
        assert status.status_code in (200, 303), status.text
        if status.status_code == 303:
            result_url = status.headers["location"]
            break
        assert status.json()["state"] in ("pending", "running"), status.text
        time.sleep(5)
    assert result_url, "o relatório do mês não ficou pronto em 15 min"
    elapsed = time.monotonic() - started

    result = edge.get(result_url)
    assert result.status_code == 200
    body = result.json()
    assert body["total_tickets"] == 5000
    assert sum(t["count"] for t in body["topics"]) == 5000

    calls = [c for c in provider.calls(last=500) if c["task"] == "topics"]
    print(f"\nrelatório do mês: {elapsed:.0f} s, {len(calls)} chamadas topics")
    assert len(calls) >= 34
    assert all(c["status"] == 200 for c in calls)
