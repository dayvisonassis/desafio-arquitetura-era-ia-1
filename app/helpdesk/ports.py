from collections.abc import Iterator
from datetime import date
from typing import Protocol

NO_MODEL = "no_model"
USAGE_LIMIT = "usage_limit"


class LanguageModelUnavailable(Exception):
    """Nenhum modelo respondeu (`NO_MODEL`) ou o gateway recusou a chave da aplicação (`USAGE_LIMIT`)."""

    def __init__(self, capability: str, reason: str):
        super().__init__(f"{capability}: {reason}")
        self.capability = capability
        self.reason = reason


class LanguageModel(Protocol):
    def complete(self, capability: str, task: str, content: str) -> str: ...

    def stream(self, capability: str, task: str, content: str) -> Iterator[str]: ...


class TicketSource(Protocol):
    def in_period(self, start: date, end: date) -> list[dict]: ...
