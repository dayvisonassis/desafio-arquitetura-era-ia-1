"""Governança: chaves com orçamento e limite de requisições recusam no gateway, antes do provider."""

import httpx


def test_budget_key_is_refused_without_provider_call(provider, gateway, access):
    refused = None
    calls_before_refusal = 0
    for _ in range(3):
        calls_before_refusal = len(provider.calls())
        response = gateway(key=access.budget)
        if 400 <= response.status_code < 500:
            refused = response
            break
        assert response.status_code == 200, response.text
    assert refused is not None, "a chave de orçamento não foi recusada em 3 chamadas"
    # recusa por orçamento, não por chave inválida
    assert refused.json()["error"]["type"] == "budget_exceeded", refused.text
    assert len(provider.calls()) == calls_before_refusal


def test_rpm_key_is_refused_without_provider_call(provider, gateway, access):
    responses = [gateway(key=access.rpm) for _ in range(2)]
    refused = [r for r in responses if r.status_code == 429]
    assert refused, [r.status_code for r in responses]
    # recusa por limite de requisições; o `type` throttling_error também vem do 429 de falta de modelo, então a
    # aplicação separa a recusa da chave pelo prefixo da mensagem "Rate limit exceeded for api_key" (gateway.py)
    assert refused[0].json()["error"]["type"] == "throttling_error", refused[0].text
    # só as chamadas aceitas chegaram ao provider: a recusa não aparece em /admin/calls
    accepted = sum(1 for r in responses if r.status_code == 200)
    assert len(provider.calls()) == accepted


def test_app_key_has_monthly_cap_and_rate_limit(access):
    response = httpx.get(
        f"{access.url}/key/info",
        params={"key": access.app},
        headers={"Authorization": f"Bearer {access.master}"},
        timeout=30,
    )
    assert response.status_code == 200, response.text
    info = response.json()["info"]
    assert info["max_budget"] == 20
    assert info["budget_duration"] == "30d"
    assert info["rpm_limit"] == 120
