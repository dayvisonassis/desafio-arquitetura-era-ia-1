from typing import Protocol


class LanguageModel(Protocol):
    def complete(self, capability: str, task: str, content: str) -> str: ...
