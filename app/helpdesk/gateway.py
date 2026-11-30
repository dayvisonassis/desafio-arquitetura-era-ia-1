from openai import APIConnectionError, APIStatusError, OpenAI

from .ports import NO_MODEL, USAGE_LIMIT, LanguageModel, LanguageModelUnavailable

# Como o gateway recusa a própria chave da aplicação: orçamento (`type` budget_exceeded) ou limite de requisições
# (`type` throttling_error e mensagem "Rate limit exceeded for api_key ..."). O status 429 sozinho não basta, e o
# `type` também não: com todos os destinos em 429 o gateway devolve 429 com `type` throttling_error e mensagem
# "litellm.RateLimitError ...", que é falta de modelo, não recusa da chave.
BUDGET_REFUSAL_TYPE = "budget_exceeded"
RATE_REFUSAL_TYPE = "throttling_error"
RATE_REFUSAL_PREFIX = "Rate limit exceeded for api_key"


def _is_key_refusal(error: APIStatusError) -> bool:
    if error.status_code != 429:
        return False
    if error.type == BUDGET_REFUSAL_TYPE:
        return True
    message = error.body.get("message") if isinstance(error.body, dict) else None
    return error.type == RATE_REFUSAL_TYPE and isinstance(message, str) and message.startswith(RATE_REFUSAL_PREFIX)


class GatewayLanguageModel(LanguageModel):
    def __init__(self, base_url: str, api_key: str):
        # Sem retries aqui: o gateway já faz as tentativas (2 por destino em 500/503 e 429, 1 em timeout, conforme
        # gateway/config.yaml), e as duas camadas se multiplicariam (docs/refactoring-plan.md, Revisões).
        # O timeout de 28 s fica abaixo dos 30 s da borda. A cadeia da F3 com o primário em timeout cabe (15 s mais
        # cerca de 10 s no outro provider); a da F2 não cabe até a fase do streaming (25 s mais cerca de 16 s): 503.
        self._client = OpenAI(api_key=api_key, base_url=base_url, max_retries=0, timeout=28)

    def complete(self, capability: str, task: str, content: str) -> str:
        try:
            response = self._client.chat.completions.create(
                model=capability,
                messages=[{"role": "user", "content": f"TASK: {task}\n{content}"}],
                max_tokens=2000,
            )
        except APIStatusError as error:
            if _is_key_refusal(error):
                raise LanguageModelUnavailable(capability, USAGE_LIMIT) from error
            if error.status_code >= 500 or error.status_code in (408, 429):
                raise LanguageModelUnavailable(capability, NO_MODEL) from error
            raise
        except APIConnectionError as error:  # inclui APITimeoutError
            raise LanguageModelUnavailable(capability, NO_MODEL) from error
        return response.choices[0].message.content
