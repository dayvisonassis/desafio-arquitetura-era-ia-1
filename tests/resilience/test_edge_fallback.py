"""Erros explícitos da aplicação, pela borda: 503 quando nenhum modelo responde, 429 só para recusa da chave."""

import json
import os
import subprocess
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
EXPECTED = REPO / "tests" / "characterization" / "expected"
RPM_KEY = os.environ.get("GOVERNANCE_RPM_KEY", "sk-demo-rpm-0001")

TICKET = {"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou e já passou do prazo, urgente"}
ONE_DAY = {"start": "2026-08-01", "end": "2026-08-01"}

DETAIL_F1 = "Classificação indisponível: nenhum modelo disponível no momento"
DETAIL_F2 = "Sugestão indisponível: nenhum modelo disponível no momento"
DETAIL_F3 = "Relatório indisponível: nenhum modelo disponível no momento"
DETAIL_F4 = "Extração indisponível: nenhum modelo com a precisão exigida está disponível"

CLASSIFICATION_BODY = {"ticket_id": "TK-00042", "category": "delivery", "priority": "high"}


def classify(edge):
    return edge.post("/tickets/classification", json=TICKET)


def extract(edge):
    return edge.post("/tickets/extraction", json=TICKET)


def test_primary_500_still_answers(provider, edge):
    provider.fail("openai", "gpt-fake-large", "error_500")
    response = classify(edge)
    assert response.status_code == 200
    assert response.json() == CLASSIFICATION_BODY


def test_no_large_follows_fallback_table(provider, edge, read_stream, reports):
    provider.fail("openai", "gpt-fake-large", "error_500")
    provider.fail("anthropic", "claude-fake-large", "error_500")

    f1 = classify(edge)
    assert f1.status_code == 200
    assert f1.json() == CLASSIFICATION_BODY

    f2 = read_stream("/tickets/reply-suggestion", TICKET)
    assert f2.status_code == 200
    assert f2.text.strip()
    assert f2.names()[-1] == "end"

    f3 = reports.run(ONE_DAY)  # sem os `large`, o relatório sai pelo `mini` e fica igual ao de sempre
    assert f3.state == "done"
    expected = json.loads((EXPECTED / "topics_2026-08-01_2026-08-01.json").read_text(encoding="utf-8"))
    assert f3.payload == expected

    f4 = extract(edge)
    assert f4.status_code == 503
    assert f4.json() == {"detail": DETAIL_F4}


def test_nothing_available_is_503(provider, edge, read_stream, reports):
    provider.fail("openai", None, "error_500")
    provider.fail("anthropic", None, "error_500")
    for call, detail in ((classify, DETAIL_F1), (extract, DETAIL_F4)):
        response = call(edge)
        assert response.status_code == 503
        assert response.json() == {"detail": detail}
    f3 = reports.run(ONE_DAY, timeout=60)  # a F3 não responde 503: o pedido termina em `failed`, com o motivo
    assert f3.state == "failed"
    assert f3.payload == {"state": "failed", "reason": DETAIL_F3}
    f2 = read_stream("/tickets/reply-suggestion", TICKET)  # falha antes do primeiro trecho: só o event: error
    assert f2.status_code == 200
    assert f2.chunks == []
    assert f2.names() == ["error"]
    assert f2.events[0][1] == {"ticket_id": "TK-00042", "message": DETAIL_F2}


def test_provider_429_is_not_usage_limit(provider, edge):
    provider.fail("openai", None, "error_429")
    provider.fail("anthropic", None, "error_429")
    response = classify(edge)
    assert response.status_code == 503
    assert response.json() == {"detail": DETAIL_F1}


def test_f1_primary_timeout_answers_within_15s(provider, edge):
    provider.fail("openai", "gpt-fake-large", "timeout")
    started = time.monotonic()
    response = classify(edge)
    elapsed = time.monotonic() - started
    assert response.status_code == 200
    assert response.json() == CLASSIFICATION_BODY
    assert elapsed < 15


def test_f1_everything_hung_answers_within_15s(provider, edge):
    provider.fail("openai", None, "timeout")
    provider.fail("anthropic", None, "timeout")
    started = time.monotonic()
    response = classify(edge)
    elapsed = time.monotonic() - started
    assert response.status_code == 503
    assert response.json() == {"detail": DETAIL_F1}
    assert elapsed < 15


def test_f3_primary_timeout_still_completes(provider, edge, reports):
    provider.fail("anthropic", "claude-fake-large", "timeout")
    started = time.monotonic()
    response = reports.submit(ONE_DAY)
    assert response.status_code == 202
    assert time.monotonic() - started < 1
    outcome = reports.wait(response.headers["location"], timeout=60)
    assert outcome.state == "done"
    assert outcome.payload["total_tickets"] == 137


PROBE = """
import sys
from helpdesk.gateway import GatewayLanguageModel
from helpdesk.ports import LanguageModelUnavailable
import os

model = GatewayLanguageModel(os.environ["HELPDESK_GATEWAY_URL"], sys.argv[1])
for _ in range(3):
    try:
        model.complete("helpdesk-classify", "classify", "Meu pedido não chegou")
        print("ok")
    except LanguageModelUnavailable as error:
        print(error.reason)
"""


def test_usage_limit_reason(provider):
    result = subprocess.run(
        ["docker", "compose", "-f", str(REPO / "compose.yaml"), "exec", "-T", "app", "python", "-c", PROBE, RPM_KEY],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    outcomes = result.stdout.split()
    assert "usage_limit" in outcomes, outcomes
