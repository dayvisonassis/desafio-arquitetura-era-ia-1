from openai import OpenAI

from .ports import LanguageModel


class GatewayLanguageModel(LanguageModel):
    def __init__(self, base_url: str, api_key: str):
        # Sem retries aqui: o gateway já faz as tentativas, e as duas camadas se multiplicariam
        # (docs/refactoring-plan.md, Revisões)
        self._client = OpenAI(api_key=api_key, base_url=base_url, max_retries=0)

    def complete(self, capability: str, task: str, content: str) -> str:
        response = self._client.chat.completions.create(
            model=capability,
            messages=[{"role": "user", "content": f"TASK: {task}\n{content}"}],
            max_tokens=2000,
        )
        return response.choices[0].message.content
