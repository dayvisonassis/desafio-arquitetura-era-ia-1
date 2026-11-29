"""Cria a chave virtual da aplicação no gateway. Só biblioteca padrão; idempotente."""

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

GATEWAY_URL = os.environ.get("GATEWAY_URL", "http://gateway:4000")
MASTER_KEY = os.environ.get("LITELLM_MASTER_KEY", "")
APP_KEY = os.environ.get("HELPDESK_GATEWAY_KEY", "")
CAPABILITIES = ["helpdesk-classify", "helpdesk-suggest", "helpdesk-topics", "helpdesk-extract"]
WAIT_SECONDS = 120
POLL_INTERVAL = 2


def fail(message: str) -> None:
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


def key_exists() -> bool:
    query = urllib.parse.urlencode({"key": APP_KEY})
    status, _ = request("GET", f"/key/info?{query}")
    return status == 200


def check() -> None:
    """Healthcheck do gateway: responde e a chave da aplicação já existe."""
    try:
        with urllib.request.urlopen(GATEWAY_URL + "/health/liveliness", timeout=5):
            pass
    except (urllib.error.URLError, OSError):
        sys.exit(1)
    sys.exit(0 if key_exists() else 1)


def main() -> None:
    if not MASTER_KEY or not APP_KEY:
        fail("Defina LITELLM_MASTER_KEY e HELPDESK_GATEWAY_KEY no ambiente.")
    if "--check" in sys.argv[1:]:
        check()
    wait_for_gateway()
    status, text = request(
        "POST",
        "/key/generate",
        {"key": APP_KEY, "key_alias": "helpdesk-app", "models": CAPABILITIES},
    )
    if status == 200:
        print("Chave virtual da aplicação criada.")
        return
    if key_exists():
        print("Chave virtual da aplicação já existe.")
        return
    fail(f"Falha ao criar a chave virtual (HTTP {status}): {text}")


if __name__ == "__main__":
    main()
