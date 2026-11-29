"""Cadeia de destinos de cada capacidade no gateway, provada pelo /admin/calls do provider simulado."""

import time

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
    calls = summary(provider.calls())
    failed = [c for c in calls if c == (primary, 500)]
    assert 1 <= len(failed) <= 2
    assert calls == failed + [(alt, 200)]


@pytest.mark.parametrize("capability", CAPABILITIES)
def test_both_large_500_uses_weak_model(provider, gateway, capability):
    task, (primary_provider, primary), (alt_provider, alt), weak = CHAINS[capability]
    provider.fail(primary_provider, primary, "error_500")
    provider.fail(alt_provider, alt, "error_500")
    response = gateway(model=capability, task=task)
    calls = summary(provider.calls())
    if weak is None:
        assert response.status_code >= 400, response.text
        assert not [c for c in calls if "mini" in c[0]]
    else:
        assert response.status_code == 200, response.text
        assert calls[-1] == (weak[1], 200)
        assert all(status == 500 for _, status in calls[:-1])


def test_primary_timeout_moves_on_without_retry(provider, gateway):
    provider.fail("openai", "gpt-fake-large", "timeout")
    started = time.monotonic()
    response = gateway(model="helpdesk-classify", task="classify")
    elapsed = time.monotonic() - started
    assert response.status_code == 200, response.text
    assert elapsed < 10
    calls = provider.calls()
    assert [c["model"] for c in calls].count("gpt-fake-large") <= 1
    assert calls[-1]["model"] == "claude-fake-large"
    assert calls[-1]["status"] == 200


def test_primary_again_after_failure(provider, gateway):
    provider.fail("openai", "gpt-fake-large", "error_500")
    assert gateway(model="helpdesk-classify", task="classify").status_code == 200
    provider.reset()
    assert gateway(model="helpdesk-classify", task="classify").status_code == 200
    assert summary(provider.calls()) == [("gpt-fake-large", 200)]


def test_cost_is_not_zero(provider, gateway):
    response = gateway(model="helpdesk-classify", task="classify")
    assert response.status_code == 200, response.text
    assert float(response.headers["x-litellm-response-cost"]) > 0
