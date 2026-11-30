"""Relatório do mês inteiro (5000 tickets) pela borda. Lento (~6 min): `-m slow`; o nome o deixa por último."""

import time

import pytest

MONTH = {"start": "2026-08-01", "end": "2026-08-31"}


@pytest.mark.slow
def test_month_report_completes(provider, reports):
    started = time.monotonic()
    response = reports.submit(MONTH)
    assert response.status_code == 202
    assert time.monotonic() - started < 1

    # Durante a espera o status responde sempre 200 (pending/running) ou 303; nunca 404, 5xx ou 504 da borda
    # (`Reports.wait` confere cada resposta e falha o teste se passar do prazo).
    outcome = reports.wait(response.headers["location"], timeout=15 * 60, since=started, interval=5)
    assert outcome.state == "done"
    assert set(outcome.seen) <= {"pending", "running"}, outcome.seen
    body = outcome.payload
    assert body["total_tickets"] == 5000
    assert sum(t["count"] for t in body["topics"]) == 5000

    calls = [c for c in provider.calls(last=500) if c["task"] == "topics"]
    assert len(calls) >= 34
    assert all(c["status"] == 200 for c in calls)
