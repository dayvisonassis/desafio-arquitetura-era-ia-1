"""Governança: chaves com orçamento e limite de requisições recusam no gateway, antes do provider."""

import os

import httpx

GATEWAY_URL = os.environ.get("GATEWAY_URL", "http://localhost:4000")
MASTER_KEY = os.environ.get("LITELLM_MASTER_KEY", "sk-gateway-master-0001")
APP_KEY = os.environ.get("HELPDESK_GATEWAY_KEY", "sk-helpdesk-app-0001")
BUDGET_KEY = os.environ.get("GOVERNANCE_BUDGET_KEY", "sk-demo-budget-0001")
RPM_KEY = os.environ.get("GOVERNANCE_RPM_KEY", "sk-demo-rpm-0001")


def test_budget_key_is_refused_without_provider_call(provider, gateway):
    refused = None
    calls_before_refusal = 0
    for _ in range(3):
        calls_before_refusal = len(provider.calls())
        response = gateway(key=BUDGET_KEY)
        if 400 <= response.status_code < 500:
            refused = response
            break
        assert response.status_code == 200, response.text
    assert refused is not None, "a chave de orçamento não foi recusada em 3 chamadas"
    # recusa por orçamento, não por chave inválida
    assert refused.json()["error"]["type"] == "budget_exceeded", refused.text
    assert len(provider.calls()) == calls_before_refusal


def test_rpm_key_is_refused_without_provider_call(provider, gateway):
    responses = [gateway(key=RPM_KEY) for _ in range(2)]
    assert any(r.status_code == 429 for r in responses), [r.status_code for r in responses]
    # só as chamadas aceitas chegaram ao provider: a recusa não aparece em /admin/calls
    accepted = sum(1 for r in responses if r.status_code == 200)
    assert len(provider.calls()) == accepted


def test_app_key_has_monthly_cap_and_rate_limit():
    response = httpx.get(
        f"{GATEWAY_URL}/key/info",
        params={"key": APP_KEY},
        headers={"Authorization": f"Bearer {MASTER_KEY}"},
        timeout=30,
    )
    assert response.status_code == 200, response.text
    info = response.json()["info"]
    assert info["max_budget"] == 20
    assert info["budget_duration"] == "30d"
    assert info["rpm_limit"] == 120
