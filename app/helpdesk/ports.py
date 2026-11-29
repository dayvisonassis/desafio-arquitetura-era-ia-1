from datetime import date
from typing import Protocol


class LanguageModel(Protocol):
    def complete(self, capability: str, task: str, content: str) -> str: ...


class TicketSource(Protocol):
    def in_period(self, start: date, end: date) -> list[dict]: ...
