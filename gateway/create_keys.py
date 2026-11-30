"""Converge as chaves virtuais do gateway: a da aplicação e as duas de demonstração. Só biblioteca padrão."""

import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import NoReturn

GATEWAY_URL = os.environ.get("GATEWAY_URL", "http://gateway:4000")
MASTER_KEY = os.environ.get("LITELLM_MASTER_KEY", "")
APP_KEY = os.environ.get("HELPDESK_GATEWAY_KEY", "")
BUDGET_KEY = os.environ.get("GOVERNANCE_BUDGET_KEY", "")
RPM_KEY = os.environ.get("GOVERNANCE_RPM_KEY", "")
CAPABILITIES = ["helpdesk-classify", "helpdesk-suggest", "helpdesk-topics", "helpdesk-extract"]
WAIT_SECONDS = 120
POLL_INTERVAL = 2

# A chave da aplicação mantém o gasto entre subidas (teto real); as de demonstração são recriadas.
APP_SPEC = {
    "key_alias": "helpdesk-app",
    "models": CAPABILITIES,
    "max_budget": 20,
    "budget_duration": "30d",
    "rpm_limit": 120,
}
BUDGET_SPEC = {"key_alias": "demo-orcamento", "models": ["helpdesk-classify"], "max_budget": 0.0001}
RPM_SPEC = {"key_alias": "demo-limite", "models": ["helpdesk-classify"], "rpm_limit": 1}


def fail(message: str) -> NoReturn:
    print(message, file=sys.stderr)
    sys.exit(1)


def request(method: str, path: str, body: dict | None = None) -> tuple[int, str]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(GATEWAY_URL + path, data=data, method=method)
    req.add_header("Authorization", f"Bearer {MASTER_KEY}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode("utf-8", errors="replace")
    except TimeoutError:
        fail(f"Tempo esgotado ao chamar {method} {path} no gateway.")
    except urllib.error.URLError as err:
        fail(f"Não foi possível conectar ao gateway em {GATEWAY_URL}: {err.reason}")


def wait_for_gateway() -> None:
    deadline = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(GATEWAY_URL + "/health/liveliness", timeout=5) as resp:
                if resp.status == 200:
                    return
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(POLL_INTERVAL)
    fail(f"O gateway não respondeu em {WAIT_SECONDS} s em {GATEWAY_URL}/health/liveliness.")


def find_key(key: str) -> dict | None:
    # /key/list filtrado pelo hash da chave responde 200 com lista vazia quando ela não existe
    # (o /key/info deixa traceback no log do gateway nesse caso).
    key_hash = hashlib.sha256(key.encode("utf-8")).hexdigest()
    query = urllib.parse.urlencode({"key_hash": key_hash, "return_full_object": "true"})
    status, text = request("GET", f"/key/list?{query}")
    if status != 200:
        fail(f"Falha ao consultar a chave no gateway (HTTP {status}): {text}")
    try:
        keys = json.loads(text)["keys"]
    except (ValueError, KeyError, TypeError):
        fail(f"Resposta inesperada do gateway ao consultar a chave: {text}")
    if not isinstance(keys, list) or len(keys) > 1 or any(not isinstance(item, dict) for item in keys):
        fail(f"Resposta inesperada do gateway ao consultar a chave: {text}")
    return keys[0] if keys else None


def key_exists(key: str) -> bool:
    return find_key(key) is not None


def generate(key: str, spec: dict) -> None:
    status, text = request("POST", "/key/generate", {"key": key, **spec})
    if status != 200:
        fail(f"Falha ao criar a chave '{spec['key_alias']}' (HTTP {status}): {text}")


def converge_app_key() -> None:
    current = find_key(APP_KEY)
    if current is not None:
        spec = dict(APP_SPEC)
        # Reenviar budget_duration recalcula budget_reset_at. Com "30d" (LiteLLM v1.102.1) a data é o dia 1º do mês
        # seguinte: reenviar no mesmo mês dá a mesma data, mas reenviar depois do dia 1º e antes do job de reset
        # empurra a data um mês para a frente sem zerar o gasto, e o reset daquele mês é pulado. Só quando o valor mudou.
        if current.get("budget_duration") == APP_SPEC["budget_duration"]:
            del spec["budget_duration"]
        status, text = request("POST", "/key/update", {"key": APP_KEY, **spec})
        if status != 200:
            fail(f"Falha ao atualizar a chave '{APP_SPEC['key_alias']}' (HTTP {status}): {text}")
        print("Chave da aplicação já existia: limites atualizados, gasto preservado.")
        return
    generate(APP_KEY, APP_SPEC)
    print("Chave da aplicação criada com teto mensal e limite de requisições.")


def recreate_demo_key(key: str, spec: dict) -> None:
    existed = key_exists(key)
    if existed:
        status, text = request("POST", "/key/delete", {"keys": [key]})
        if status != 200:
            fail(f"Falha ao apagar a chave '{spec['key_alias']}' (HTTP {status}): {text}")
    generate(key, spec)
    # Apagar a chave não limpa o contador de gasto em memória do gateway (a mesma chave volta com o
    # gasto antigo); zerar explicitamente garante que o roteiro de orçamento funcione a cada subida.
    status, text = request("POST", f"/key/{urllib.parse.quote(key, safe='')}/reset_spend", {"reset_to": 0})
    if status != 200:
        fail(f"Falha ao zerar o gasto da chave '{spec['key_alias']}' (HTTP {status}): {text}")
    print(f"Chave de demonstração '{spec['key_alias']}' {'recriada' if existed else 'criada'} com gasto zerado.")


def main() -> None:
    required = {
        "LITELLM_MASTER_KEY": MASTER_KEY,
        "HELPDESK_GATEWAY_KEY": APP_KEY,
        "GOVERNANCE_BUDGET_KEY": BUDGET_KEY,
        "GOVERNANCE_RPM_KEY": RPM_KEY,
    }
    missing = [name for name, value in required.items() if not value]
    if missing:
        fail("Defina no ambiente: " + ", ".join(missing) + ".")
    wait_for_gateway()
    converge_app_key()
    recreate_demo_key(BUDGET_KEY, BUDGET_SPEC)
    recreate_demo_key(RPM_KEY, RPM_SPEC)


if __name__ == "__main__":
    main()
