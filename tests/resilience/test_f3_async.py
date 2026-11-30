"""F3 assíncrona (Asynchronous Request-Reply), pela borda: 202 imediato, estados, 404, falhas em até 60 s e fila."""

import json
import re
import time

DETAIL_F3 = "Relatório indisponível: nenhum modelo disponível no momento"
USAGE_LIMIT_DETAIL = "Limite de uso de IA da aplicação atingido"
INTERNAL_ERROR_DETAIL = "Falha interna ao gerar o relatório"

ONE_DAY = {"start": "2026-08-01", "end": "2026-08-01"}
TWO_DAYS = {"start": "2026-08-01", "end": "2026-08-02"}
TWO_BATCHES = {"start": "2026-08-27", "end": "2026-08-27"}  # 186 tickets: dois lotes de até 150


def test_f3_post_is_fast_and_carries_headers(provider, edge, reports):
    started = time.monotonic()
    first = reports.submit(TWO_DAYS)
    assert time.monotonic() - started < 1
    assert first.status_code == 202
    assert first.content == b""
    assert re.fullmatch(r"/reports/topics/status/[0-9a-f]{32}", first.headers["location"])
    assert first.headers["retry-after"] == "5"

    started = time.monotonic()
    second = reports.submit(TWO_DAYS)  # com o trabalhador ocupado, o POST continua rápido
    assert time.monotonic() - started < 1
    assert second.status_code == 202
    status = edge.get(second.headers["location"])
    assert status.status_code == 200
    assert status.json() == {"state": "pending"}
    assert status.headers["retry-after"] == "5"

    assert reports.wait(first.headers["location"]).state == "done"
    assert reports.wait(second.headers["location"]).state == "done"


def test_f3_status_lifecycle(provider, edge, reports):
    response = reports.submit(TWO_BATCHES)
    status_url = response.headers["location"]
    job_id = status_url.rsplit("/", 1)[1]
    progresses: list[str] = []
    states: list[str] = []
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        status = edge.get(status_url)
        if status.status_code == 303:
            assert status.headers["location"] == f"/reports/topics/{job_id}"
            break
        assert status.status_code == 200
        body = status.json()
        states.append(body["state"])
        if body["state"] == "running":
            assert "progress" in body, body  # `running` sempre traz o progresso
            progresses.append(body["progress"])
        time.sleep(0.2)
    else:
        raise AssertionError("o relatório não ficou pronto em 120 s")

    assert "running" in states
    assert progresses and all(re.fullmatch(r"\d+/186", p) for p in progresses), progresses
    result = edge.get(f"/reports/topics/{job_id}")
    assert result.status_code == 200
    body = result.json()
    assert body["total_tickets"] == 186
    assert sum(t["count"] for t in body["topics"]) == 186


def test_f3_unknown_and_unfinished_ids_are_404(provider, edge, reports):
    assert edge.get("/reports/topics/status/inexistente").status_code == 404
    assert edge.get("/reports/topics/inexistente").status_code == 404

    response = reports.submit(TWO_DAYS)
    status_url = response.headers["location"]
    job_id = status_url.rsplit("/", 1)[1]
    unfinished = edge.get(f"/reports/topics/{job_id}")  # ainda não está pronto
    assert unfinished.status_code == 404
    assert "detail" in unfinished.json()
    assert reports.wait(status_url).state == "done"


def test_f3_both_providers_500_fails_within_60s(provider, reports):
    provider.fail("openai", None, "error_500")
    provider.fail("anthropic", None, "error_500")

    single = reports.run(ONE_DAY, timeout=60)
    assert single.state == "failed"
    assert single.payload == {"state": "failed", "reason": DETAIL_F3}
    assert single.elapsed < 60

    started = time.monotonic()
    urls = [reports.submit(ONE_DAY).headers["location"] for _ in range(2)]
    outcomes = [reports.wait(url, timeout=60, since=started) for url in urls]
    assert [o.state for o in outcomes] == ["failed", "failed"]
    assert all(o.payload["reason"] == DETAIL_F3 for o in outcomes)
    assert time.monotonic() - started < 60


def test_f3_both_providers_hung_fails_within_60s(provider, reports):
    provider.fail("openai", None, "timeout")
    provider.fail("anthropic", None, "timeout")

    single = reports.run(ONE_DAY, timeout=60)
    assert single.state == "failed"
    assert single.payload == {"state": "failed", "reason": DETAIL_F3}
    assert single.elapsed < 60
    print(f"\nF3 com os dois providers travados: failed em {single.elapsed:.1f} s")

    started = time.monotonic()
    urls = [reports.submit(ONE_DAY).headers["location"] for _ in range(2)]  # o segundo falha junto com o primeiro
    outcomes = [reports.wait(url, timeout=60, since=started) for url in urls]
    assert [o.state for o in outcomes] == ["failed", "failed"]
    assert time.monotonic() - started < 60
    print(f"\nF3 com os dois providers travados, dois pedidos: failed em {time.monotonic() - started:.1f} s")


def test_f3_works_after_failure(provider, reports):
    provider.fail("openai", None, "error_500")
    provider.fail("anthropic", None, "error_500")
    assert reports.run(ONE_DAY, timeout=60).state == "failed"

    provider.reset()
    outcome = reports.run(ONE_DAY, timeout=60)
    assert outcome.state == "done"
    assert outcome.payload["total_tickets"] == 137


def test_f3_both_large_hung_uses_mini(provider, reports):
    provider.fail("anthropic", "claude-fake-large", "timeout")
    provider.fail("openai", "gpt-fake-large", "timeout")
    outcome = reports.run(ONE_DAY, timeout=60)
    print(f"\nF3 com os dois large travados, um lote: done em {outcome.elapsed:.1f} s")
    assert outcome.state == "done"
    assert outcome.elapsed <= 45
    assert outcome.payload["total_tickets"] == 137
    calls = [c for c in provider.calls() if c["task"] == "topics"]
    assert any(c["model"] == "gpt-fake-mini" and c["status"] == 200 for c in calls), calls


# Os testes abaixo rodam dentro do contêiner, com uma porta falsa no lugar do gateway. O processo da sonda tem a sua
# própria fila e o seu trabalhador (separados dos do servidor), e a sonda espera o pedido terminar antes de sair.

PROBE_HEAD = """
import json, time
from datetime import date
from helpdesk import main, report
from helpdesk.ports import USAGE_LIMIT, LanguageModelUnavailable
from helpdesk.schemas import PeriodInput

PERIOD = PeriodInput(start=date(2026, 8, 1), end=date(2026, 8, 1))
ANSWER = json.dumps({"topics": [{"topic": "entrega", "count": 1, "examples": ["TK-1"]}]})


class Tickets:
    def __init__(self, count):
        self.count = count

    def in_period(self, start, end):
        return [{"id": f"TK-{i}", "text": "texto"} for i in range(self.count)]


def finish(job_id, seconds=20):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        job = main.jobs.find(job_id)
        if job.state in ("done", "failed"):
            return job
        time.sleep(0.05)
    raise SystemExit("o pedido ficou preso em " + main.jobs.find(job_id).state)
"""

UNEXPECTED_FAILURE_PROBE = PROBE_HEAD + """
class Broken:
    def complete(self, capability, task, content):
        raise RuntimeError("falha inesperada")


class Working:
    def complete(self, capability, task, content):
        return ANSWER


failed = finish(report.start(PERIOD, Broken(), Tickets(10), main.jobs))
after = finish(report.start(PERIOD, Working(), Tickets(10), main.jobs))  # o trabalhador sobreviveu à exceção
print(json.dumps({"failed": failed.model_dump(mode="json"), "after": after.model_dump(mode="json")}))
"""


def test_f3_unexpected_failure_is_failed(run_in_container):
    outcome = run_in_container(UNEXPECTED_FAILURE_PROBE)
    assert outcome["failed"]["state"] == "failed"
    assert outcome["failed"]["reason"] == INTERNAL_ERROR_DETAIL
    assert outcome["after"]["state"] == "done"
    assert outcome["after"]["report"]["total_tickets"] == 10


USAGE_LIMIT_PROBE = PROBE_HEAD + """
class Refuses:
    def __init__(self):
        self.calls = 0

    def complete(self, capability, task, content):
        self.calls += 1
        if self.calls == 2:
            raise LanguageModelUnavailable(capability, USAGE_LIMIT)
        return ANSWER


job = finish(report.start(PERIOD, Refuses(), Tickets(200), main.jobs))  # 200 tickets: dois lotes
print(json.dumps(job.model_dump(mode="json")))
"""


def test_f3_usage_limit_in_the_middle(run_in_container):
    outcome = run_in_container(USAGE_LIMIT_PROBE)
    assert outcome["state"] == "failed"
    assert outcome["reason"] == USAGE_LIMIT_DETAIL
    assert outcome["report"] is None
