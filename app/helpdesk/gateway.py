from openai import OpenAI

from .ports import LanguageModel


class GatewayLanguageModel(LanguageModel):
    def __init__(self, base_url: str, api_key: str):
        # Retries ficam só no gateway até a fase 6: aqui seriam multiplicados
        self._client = OpenAI(api_key=api_key, base_url=base_url, max_retries=0)

    def complete(self, capability: str, task: str, content: str) -> str:
        response = self._client.chat.completions.create(
            model=capability,
            messages=[{"role": "user", "content": f"TASK: {task}\n{content}"}],
            max_tokens=2000,
        )
        return response.choices[0].message.content
