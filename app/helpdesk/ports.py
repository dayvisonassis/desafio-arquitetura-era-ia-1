from collections.abc import Callable, Iterator
from datetime import date
from typing import Protocol

from .schemas import ReportJob, TopicsReport

NO_MODEL = "no_model"
USAGE_LIMIT = "usage_limit"
USAGE_LIMIT_DETAIL = "Limite de uso de IA da aplicação atingido"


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


class ReportJobs(Protocol):
    def submit(
        self,
        work: Callable[[Callable[[int, int], None]], TopicsReport],
        reason_of: Callable[[Exception], str],
    ) -> str:
        """Enfileira `work` (que recebe `progresso(processados, total)`) e devolve o id sem esperar o resultado.

        `reason_of` traduz a exceção do trabalho no motivo que o cliente vê quando o pedido termina em `failed`.
        """
        ...

    def find(self, job_id: str) -> ReportJob | None: ...
