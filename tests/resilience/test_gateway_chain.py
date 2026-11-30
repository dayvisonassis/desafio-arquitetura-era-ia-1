"""Cadeia de destinos de cada capacidade no gateway, provada pelo /admin/calls do provider simulado."""

import time

import httpx
import pytest

# capacidade -> (tarefa, (provider, modelo) primário, (provider, modelo) equivalente, modelo fraco ou None)
CHAINS = {
    "helpdesk-classify": (
        "classify",
        ("openai", "gpt-fake-large"),
        ("anthropic", "claude-fake-large"),
        ("anthropic", "claude-fake-mini"),
    ),
    "helpdesk-suggest": (
        "suggest",
        ("anthropic", "claude-fake-large"),
        ("openai", "gpt-fake-large"),
        ("openai", "gpt-fake-mini"),
    ),
    "helpdesk-topics": (
        "topics",
        ("anthropic", "claude-fake-large"),
        ("openai", "gpt-fake-large"),
        ("openai", "gpt-fake-mini"),
    ),
    "helpdesk-extract": (
        "extract",
        ("openai", "gpt-fake-large"),
        ("anthropic", "claude-fake-large"),
        None,
    ),
}
CAPABILITIES = list(CHAINS)


def summary(calls: list[dict]) -> list[tuple[str, int]]:
    return [(call["model"], call["status"]) for call in calls]


@pytest.mark.parametrize("capability", CAPABILITIES)
def test_normal_call_uses_primary_large(provider, gateway, capability):
    task, (_, primary), _, _ = CHAINS[capability]
    response = gateway(model=capability, task=task)
    assert response.status_code == 200, response.text
    assert summary(provider.calls()) == [(primary, 200)]


@pytest.mark.parametrize("capability", CAPABILITIES)
def test_primary_500_falls_back_to_other_provider(provider, gateway, capability):
    task, (primary_provider, primary), (_, alt), _ = CHAINS[capability]
    provider.fail(primary_provider, primary, "error_500")
    response = gateway(model=capability, task=task)
    assert response.status_code == 200, response.text
    # 2 tentativas no primário (1 retry), depois o sucesso no equivalente.
    assert summary(provider.calls()) == [(primary, 500)] * 2 + [(alt, 200)]


@pytest.mark.parametrize("capability", CAPABILITIES)
def test_both_large_500_uses_weak_model(provider, gateway, capability):
    task, (primary_provider, primary), (alt_provider, alt), weak = CHAINS[capability]
    provider.fail(primary_provider, primary, "error_500")
    provider.fail(alt_provider, alt, "error_500")
    response = gateway(model=capability, task=task)
    calls = summary(provider.calls())
    exhausted = [(primary, 500)] * 2 + [(alt, 500)] * 2
    if weak is None:
        assert response.status_code >= 400, response.text
        assert calls == exhausted
    else:
        assert response.status_code == 200, response.text
        assert calls == exhausted + [(weak[1], 200)]


def test_primary_timeout_moves_on_without_retry(provider, gateway):
    provider.fail("openai", "gpt-fake-large", "timeout")
    started = time.monotonic()
    response = gateway(model="helpdesk-classify", task="classify")
    elapsed = time.monotonic() - started
    assert response.status_code == 200, response.text
    assert elapsed < 10
    # uma tentativa só no primário (sem retry em timeout), registrada como 504, e o sucesso no equivalente
    assert summary(provider.calls()) == [("gpt-fake-large", 504), ("claude-fake-large", 200)]


def test_topics_timeout_is_15s_per_attempt(provider, gateway):
    provider.fail("anthropic", "claude-fake-large", "timeout")
    started = time.monotonic()
    response = gateway(model="helpdesk-topics", task="topics")
    elapsed = time.monotonic() - started
    assert response.status_code == 200, response.text
    assert 14 <= elapsed < 25, elapsed  # 15 s do `timeout` do `topics`, mais a chamada ao equivalente
    assert summary(provider.calls()) == [("claude-fake-large", 504), ("gpt-fake-large", 200)]


def test_suggest_stream_timeout_is_5s(provider, access):
    # Streaming direto no gateway: sem o `stream_timeout` (5 s) valeria o `timeout` de 25 s.
    provider.fail("anthropic", "claude-fake-large", "timeout")
    started = time.monotonic()
    first_chunk_at = None
    with httpx.stream(
        "POST",
        f"{access.url}/v1/chat/completions",
        headers={"Authorization": f"Bearer {access.app}"},
        json={
            "model": "helpdesk-suggest",
            "max_tokens": 2000,
            "stream": True,
            "messages": [{"role": "user", "content": "TASK: suggest\nMeu pedido não chegou"}],
        },
        timeout=60,
    ) as response:
        assert response.status_code == 200
        for line in response.iter_lines():
            if line.startswith("data:") and "[DONE]" not in line:
                first_chunk_at = time.monotonic() - started
                break
    assert first_chunk_at is not None
    assert first_chunk_at < 8, first_chunk_at
    assert summary(provider.calls()) == [("claude-fake-large", 504), ("gpt-fake-large", 200)]


def test_primary_again_after_failure(provider, gateway):
    provider.fail("openai", "gpt-fake-large", "error_500")
    assert gateway(model="helpdesk-classify", task="classify").status_code == 200
    provider.reset()
    assert gateway(model="helpdesk-classify", task="classify").status_code == 200
    assert summary(provider.calls()) == [("gpt-fake-large", 200)]


def test_cost_matches_configured_prices(provider, gateway):
    response = gateway(model="helpdesk-classify", task="classify")
    assert response.status_code == 200, response.text
    usage = response.json()["usage"]
    # Preços por token de gpt-fake-large: os do bloco `helpdesk-classify` de gateway/config.yaml (input_cost_per_token e
    # output_cost_per_token), que vêm do README do provider. Copiados aqui para não ler o YAML (dependência nova).
    expected = usage["prompt_tokens"] * 0.0000025 + usage["completion_tokens"] * 0.00001
    assert expected > 0
    assert float(response.headers["x-litellm-response-cost"]) == pytest.approx(expected, abs=1e-9, rel=0)
