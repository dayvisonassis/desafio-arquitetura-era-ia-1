from collections.abc import Iterator, Mapping
from contextlib import contextmanager

from openai import APIConnectionError, APIError, APIStatusError, OpenAI

from .ports import NO_MODEL, USAGE_LIMIT, LanguageModel, LanguageModelUnavailable

# Como o gateway recusa a própria chave da aplicação: orçamento (`type` budget_exceeded) ou limite de requisições
# (`type` throttling_error e mensagem "Rate limit exceeded for api_key ..."). O status 429 sozinho não basta, e o
# `type` também não: com todos os destinos em 429 o gateway devolve 429 com `type` throttling_error e mensagem
# "litellm.RateLimitError ...", que é falta de modelo, não recusa da chave.
BUDGET_REFUSAL_TYPE = "budget_exceeded"
RATE_REFUSAL_TYPE = "throttling_error"
RATE_REFUSAL_PREFIX = "Rate limit exceeded for api_key"
DEFAULT_TIMEOUT = 28


def _is_key_refusal(error: APIStatusError) -> bool:
    if error.status_code != 429:
        return False
    if error.type == BUDGET_REFUSAL_TYPE:
        return True
    message = error.body.get("message") if isinstance(error.body, dict) else None
    return error.type == RATE_REFUSAL_TYPE and isinstance(message, str) and message.startswith(RATE_REFUSAL_PREFIX)


@contextmanager
def _classified(capability: str):
    """Traduz as falhas da chamada ao gateway: recusa da chave, falta de modelo; o resto segue como está."""
    try:
        yield
    except APIStatusError as error:
        if _is_key_refusal(error):
            raise LanguageModelUnavailable(capability, USAGE_LIMIT) from error
        if error.status_code >= 500 or error.status_code in (408, 429):
            raise LanguageModelUnavailable(capability, NO_MODEL) from error
        raise
    except APIConnectionError as error:  # inclui APITimeoutError
        raise LanguageModelUnavailable(capability, NO_MODEL) from error


class GatewayLanguageModel(LanguageModel):
    def __init__(self, base_url: str, api_key: str, timeouts: Mapping[str, float] | None = None):
        # Sem retries aqui: o gateway já faz as tentativas (2 por destino em 500/503 e 429, 1 em timeout, conforme
        # gateway/config.yaml), e as duas camadas se multiplicariam (docs/refactoring-plan.md, Revisões).
        # O timeout padrão de 28 s fica abaixo dos 30 s da borda; `timeouts` o troca por capacidade. No streaming
        # ele vale entre um pedaço de resposta e o seguinte; quem limita a espera até o primeiro trecho é o
        # `stream_timeout` do gateway.
        self._client = OpenAI(api_key=api_key, base_url=base_url, max_retries=0, timeout=DEFAULT_TIMEOUT)
        self._timeouts = dict(timeouts or {})

    def _timeout(self, capability: str) -> float:
        return self._timeouts.get(capability, DEFAULT_TIMEOUT)

    def complete(self, capability: str, task: str, content: str) -> str:
        with _classified(capability):
            response = self._client.chat.completions.create(
                model=capability,
                messages=[{"role": "user", "content": f"TASK: {task}\n{content}"}],
                max_tokens=2000,
                timeout=self._timeout(capability),
            )
        return response.choices[0].message.content

    def stream(self, capability: str, task: str, content: str) -> Iterator[str]:
        with _classified(capability):
            response = self._client.chat.completions.create(
                model=capability,
                messages=[{"role": "user", "content": f"TASK: {task}\n{content}"}],
                max_tokens=2000,
                stream=True,
                timeout=self._timeout(capability),
            )
        try:
            for chunk in response:
                if not chunk.choices:
                    continue
                text = chunk.choices[0].delta.content
                if text:
                    yield text
        except APIError as error:  # falha no meio do stream: o SDK a levanta como APIError simples
            raise LanguageModelUnavailable(capability, NO_MODEL) from error
        finally:
            response.close()
