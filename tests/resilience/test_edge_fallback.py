"""Falhas explícitas da aplicação, pela borda: F1 e F4 com 503, F2 com `event: error`, F3 com `failed`.

O 429 fica só para a recusa da chave da aplicação.
"""

import json
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
EXPECTED = REPO / "tests" / "characterization" / "expected"
USAGE_LIMIT_DETAIL = "Limite de uso de IA da aplicação atingido"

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


def test_nothing_available_fails_explicitly_in_every_feature(provider, edge, read_stream, reports):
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
    expected = json.loads((EXPECTED / "topics_2026-08-01_2026-08-01.json").read_text(encoding="utf-8"))
    assert outcome.payload == expected


PROBE = """
import json, os
from helpdesk.gateway import GatewayLanguageModel
from helpdesk.ports import LanguageModelUnavailable

model = GatewayLanguageModel(os.environ["HELPDESK_GATEWAY_URL"], KEY)
outcomes = []
for _ in range(3):
    try:
        model.complete("helpdesk-classify", "classify", "Meu pedido não chegou")
        outcomes.append("ok")
    except LanguageModelUnavailable as error:
        outcomes.append(error.reason)
print(json.dumps(outcomes))
"""


@pytest.mark.parametrize("key_name", ["rpm", "budget"])
def test_usage_limit_reason(provider, run_in_container, access, key_name):
    # Recusa da chave (limite de requisições ou orçamento) vira `usage_limit`, não falta de modelo.
    outcomes = run_in_container(f"KEY = {getattr(access, key_name)!r}\n" + PROBE)
    assert "usage_limit" in outcomes, outcomes
    assert "no_model" not in outcomes, outcomes


HANDLER_PROBE = """
import json
from helpdesk import main
from helpdesk.ports import NO_MODEL, USAGE_LIMIT, LanguageModelUnavailable

out = {}
for name, reason in (("usage_limit", USAGE_LIMIT), ("no_model", NO_MODEL)):
    try:
        raise LanguageModelUnavailable("helpdesk-classify", reason) from RuntimeError("causa-original-xyz")
    except LanguageModelUnavailable as error:
        response = main.language_model_unavailable(None, error)
        out[name] = {"status": response.status_code, "body": json.loads(response.body)}
print(json.dumps(out))
"""


def test_unavailable_handler_status_and_cause_log(run_in_container_logged):
    outcome, stderr = run_in_container_logged(HANDLER_PROBE)
    assert outcome["usage_limit"] == {"status": 429, "body": {"detail": USAGE_LIMIT_DETAIL}}
    assert outcome["no_model"] == {"status": 503, "body": {"detail": DETAIL_F1}}
    # o handler registra a causa original no log da aplicação (stderr do processo da sonda)
    assert "Sem modelo para helpdesk-classify" in stderr
    assert "causa-original-xyz" in stderr
