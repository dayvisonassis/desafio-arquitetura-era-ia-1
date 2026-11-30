import json
from collections.abc import Callable

from fastapi import HTTPException

from .ports import USAGE_LIMIT, USAGE_LIMIT_DETAIL, LanguageModel, LanguageModelUnavailable, ReportJobs, TicketSource
from .schemas import PeriodInput, Topic, TopicsReport

CAPABILITY = "helpdesk-topics"
TICKETS_PER_CALL = 150
UNAVAILABLE_DETAIL = "Relatório indisponível: nenhum modelo disponível no momento"
INTERNAL_ERROR_DETAIL = "Falha interna ao gerar o relatório"


def reason_of(error: Exception) -> str:
    """Motivo que o cliente vê quando o relatório termina em `failed`."""
    if isinstance(error, LanguageModelUnavailable):
        return USAGE_LIMIT_DETAIL if error.reason == USAGE_LIMIT else UNAVAILABLE_DETAIL
    return INTERNAL_ERROR_DETAIL


def start(period: PeriodInput, language_model: LanguageModel, ticket_source: TicketSource, jobs: ReportJobs) -> str:
    """Valida o período (422 na hora, antes de enfileirar) e enfileira o relatório; devolve o id do pedido."""
    if period.start > period.end:
        raise HTTPException(status_code=422, detail="A data inicial é posterior à data final")
    return jobs.submit(lambda on_progress: build(period, language_model, ticket_source, on_progress), reason_of)


def build(
    period: PeriodInput,
    language_model: LanguageModel,
    ticket_source: TicketSource,
    on_progress: Callable[[int, int], None],
) -> TopicsReport:
    selected = ticket_source.in_period(period.start, period.end)
    on_progress(0, len(selected))

    # O mês inteiro não cabe numa chamada: processa em lotes, um depois do outro.
    totals: dict[str, dict] = {}
    for first in range(0, len(selected), TICKETS_PER_CALL):
        batch = selected[first:first + TICKETS_PER_CALL]
        content = "\n".join(f"[{t['id']}] {t['text']}" for t in batch)
        answer = json.loads(language_model.complete(CAPABILITY, "topics", content))
        for item in answer["topics"]:
            current = totals.setdefault(item["topic"], {"count": 0, "examples": []})
            current["count"] += item["count"]
            current["examples"] = (current["examples"] + item["examples"])[:3]
        on_progress(first + len(batch), len(selected))

    items = [Topic(topic=name, **data) for name, data in totals.items()]
    items.sort(key=lambda t: (-t.count, t.topic))
    return TopicsReport(start=period.start, end=period.end, total_tickets=len(selected), topics=items)
