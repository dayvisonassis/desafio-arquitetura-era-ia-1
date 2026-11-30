"""F2 em streaming, pela borda: primeiro trecho cedo e toda falha, antes ou durante o stream, como `200` + `event: error`."""

import json
import time
from pathlib import Path

PATH = "/tickets/reply-suggestion"
REPO = Path(__file__).resolve().parents[2]
EXPECTED = REPO / "tests" / "characterization" / "expected"
TICKET = {"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou e já passou do prazo, urgente"}
DETAIL_F2 = "Sugestão indisponível: nenhum modelo disponível no momento"
USAGE_LIMIT_DETAIL = "Limite de uso de IA da aplicação atingido"
STREAM_ERROR = {"ticket_id": "TK-00042", "message": "A geração foi interrompida"}


def expected_text() -> str:
    return json.loads((EXPECTED / "reply_suggestion_example.json").read_text(encoding="utf-8"))["suggestion"]


def summary(calls: list[dict]) -> list[tuple[str, int]]:
    return [(call["model"], call["status"]) for call in calls]


def test_f2_first_chunk_is_early(provider, read_stream):
    result = read_stream(PATH, TICKET)
    assert result.status_code == 200
    assert result.headers["content-type"].startswith("text/event-stream")
    assert len(result.chunks) > 1
    assert result.names()[-1] == "end"
    assert result.first_chunk_at <= 1.5
    assert result.first_chunk_at < result.total / 2


def test_f2_primary_500_streams_from_other_provider(provider, read_stream):
    provider.fail("anthropic", "claude-fake-large", "error_500")
    result = read_stream(PATH, TICKET)
    assert result.status_code == 200
    assert result.text == expected_text()
    assert summary(provider.calls()) == [("claude-fake-large", 500)] * 2 + [("gpt-fake-large", 200)]


def test_f2_primary_hung_starts_within_8s(provider, read_stream):
    provider.fail("anthropic", "claude-fake-large", "timeout")
    result = read_stream(PATH, TICKET)
    assert result.status_code == 200
    assert result.first_chunk_at < 8
    assert result.text == expected_text()
    assert result.names()[-1] == "end"


def test_f2_both_large_hung_uses_mini(provider, read_stream):
    provider.fail("anthropic", "claude-fake-large", "timeout")
    provider.fail("openai", "gpt-fake-large", "timeout")
    result = read_stream(PATH, TICKET)
    assert result.status_code == 200
    assert result.text.strip()
    assert ("gpt-fake-mini", 200) in summary(provider.calls())
    assert result.first_chunk_at < 15


def test_f2_both_large_slow_uses_mini(provider, read_stream):
    provider.fail("anthropic", "claude-fake-large", "slow")
    provider.fail("openai", "gpt-fake-large", "slow")
    result = read_stream(PATH, TICKET)
    assert result.status_code == 200
    assert result.text.strip()
    assert result.names()[-1] == "end"
    # os dois large são cortados em ~5 s (o provider registra o streaming cortado com 200) e o mini responde
    assert summary(provider.calls()) == [("claude-fake-large", 200), ("gpt-fake-large", 200), ("gpt-fake-mini", 200)]
    assert result.first_chunk_at < 15


def test_f2_everything_429_tries_each_destination_twice(provider, read_stream):
    provider.fail("anthropic", None, "error_429")
    provider.fail("openai", None, "error_429")
    result = read_stream(PATH, TICKET)
    assert result.status_code == 200
    assert result.chunks == []
    assert result.names() == ["error"]
    assert result.events[0][1] == {"ticket_id": "TK-00042", "message": DETAIL_F2}
    assert summary(provider.calls()) == (
        [("claude-fake-large", 429)] * 2 + [("gpt-fake-large", 429)] * 2 + [("gpt-fake-mini", 429)] * 2
    )
    assert result.total < 30


def test_f2_everything_hung_is_error_event(provider, read_stream):
    provider.fail("anthropic", None, "timeout")
    provider.fail("openai", None, "timeout")
    result = read_stream(PATH, TICKET)
    assert result.status_code == 200  # nunca 504 da borda
    assert result.chunks == []
    assert result.names() == ["error"]
    assert result.events[0][1] == {"ticket_id": "TK-00042", "message": DETAIL_F2}
    assert result.total < 30


def test_f2_midstream_error_becomes_error_event(provider, read_stream):
    provider.fail("anthropic", "claude-fake-large", "midstream_error")
    result = read_stream(PATH, TICKET)
    assert result.status_code == 200
    assert len(result.chunks) > 0
    assert result.names()[-1] == "error"
    assert "end" not in result.names()
    assert result.events[-1][1] == STREAM_ERROR


UNEXPECTED_FAILURE_PROBE = """
import asyncio, json
from helpdesk import main
from helpdesk.schemas import TicketInput


class Broken:
    def stream(self, capability, task, content):
        yield "Ola"
        raise RuntimeError("falha inesperada")


async def run():
    main.language_model = Broken()
    response = main.suggest_reply(TicketInput(ticket_id="TK-00042", text="x"))
    parts = [part.decode() if isinstance(part, bytes) else part async for part in response.body_iterator]
    print(json.dumps({"parts": parts, "headers": dict(response.headers)}))


asyncio.run(run())
"""


def test_f2_unexpected_failure_becomes_error_event(run_in_container_logged):
    outcome, stderr = run_in_container_logged(UNEXPECTED_FAILURE_PROBE)
    # A borda (nginx) consome o X-Accel-Buffering e não o repassa ao cliente; por isso o header é conferido na aplicação.
    assert outcome["headers"]["x-accel-buffering"] == "no"
    parts = outcome["parts"]
    assert parts[0] == 'data: {"chunk": "Ola"}\n\n'
    last = parts[-1].strip().splitlines()
    assert last[0] == "event: error"
    assert json.loads(last[1].removeprefix("data: ")) == STREAM_ERROR
    assert not any(part.startswith("event: end") for part in parts)
    # a falha inesperada também chega ao log da aplicação, com a causa
    assert "Falha inesperada no stream da sugestão de resposta do ticket TK-00042" in stderr
    assert "falha inesperada" in stderr


USAGE_LIMIT_PROBE = """
import asyncio, json
from helpdesk import main
from helpdesk.ports import USAGE_LIMIT, LanguageModelUnavailable
from helpdesk.schemas import TicketInput


class Refused:
    def stream(self, capability, task, content):
        raise LanguageModelUnavailable(capability, USAGE_LIMIT)
        yield ""


async def run():
    main.language_model = Refused()
    response = main.suggest_reply(TicketInput(ticket_id="TK-00042", text="x"))
    parts = [part.decode() if isinstance(part, bytes) else part async for part in response.body_iterator]
    print(json.dumps({"status": response.status_code, "parts": parts}))


asyncio.run(run())
"""


def test_f2_usage_limit_is_error_event_only(run_in_container_logged):
    outcome, stderr = run_in_container_logged(USAGE_LIMIT_PROBE)
    assert outcome["status"] == 200
    assert len(outcome["parts"]) == 1
    lines = outcome["parts"][0].strip().splitlines()
    assert lines[0] == "event: error"
    assert json.loads(lines[1].removeprefix("data: ")) == {"ticket_id": "TK-00042", "message": USAGE_LIMIT_DETAIL}
    # a falta de modelo também deixa uma linha no log, como nas outras features
    assert "Sem modelo para" in stderr


SLOW_FIRST_CHUNK_PROBE = """
import asyncio, json, time
from helpdesk import main
from helpdesk.schemas import TicketInput


class SlowStart:
    def stream(self, capability, task, content):
        time.sleep(2)
        yield "Ola"


async def run():
    main.language_model = SlowStart()
    started = time.monotonic()
    response = main.suggest_reply(TicketInput(ticket_id="TK-00042", text="x"))
    returned_in = time.monotonic() - started
    first = await response.body_iterator.__anext__()
    print(json.dumps({"returned_in": returned_in, "first": first.decode() if isinstance(first, bytes) else first}))


asyncio.run(run())
"""


def test_f2_response_returns_before_first_chunk(run_in_container):
    outcome = run_in_container(SLOW_FIRST_CHUNK_PROBE)
    assert outcome["returned_in"] < 0.5
    assert outcome["first"] == 'data: {"chunk": "Ola"}\n\n'


def test_closed_stream_does_not_block_server(provider, edge):
    with edge.stream("POST", PATH, json=TICKET) as response:
        assert response.status_code == 200
        next(response.iter_lines())
    started = time.monotonic()
    classification = edge.post("/tickets/classification", json=TICKET)
    assert classification.status_code == 200
    assert time.monotonic() - started < 10
