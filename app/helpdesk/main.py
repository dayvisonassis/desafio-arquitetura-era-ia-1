import json
import logging
import os
from collections.abc import Iterator

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from . import classification, extraction, report, suggestion
from .gateway import GatewayLanguageModel
from .ports import USAGE_LIMIT, LanguageModelUnavailable
from .schemas import Classification, OrderData, PeriodInput, TicketInput, TopicsReport
from .tickets import JsonlTicketSource

logger = logging.getLogger("uvicorn.error")

TICKETS_FILE = "/data/tickets.jsonl"
STREAM_ERROR_MESSAGE = "A geração foi interrompida"
USAGE_LIMIT_DETAIL = "Limite de uso de IA da aplicação atingido"
NO_MODEL_DETAILS = {
    classification.CAPABILITY: "Classificação indisponível: nenhum modelo disponível no momento",
    suggestion.CAPABILITY: "Sugestão indisponível: nenhum modelo disponível no momento",
    report.CAPABILITY: "Relatório indisponível: nenhum modelo disponível no momento",
    extraction.CAPABILITY: "Extração indisponível: nenhum modelo com a precisão exigida está disponível",
}

app = FastAPI(title="Helpdesk")
language_model = GatewayLanguageModel(os.environ["HELPDESK_GATEWAY_URL"], os.environ["HELPDESK_GATEWAY_KEY"])
ticket_source = JsonlTicketSource(TICKETS_FILE)


@app.exception_handler(LanguageModelUnavailable)
def language_model_unavailable(request: Request, error: LanguageModelUnavailable) -> JSONResponse:
    if error.reason == USAGE_LIMIT:
        return JSONResponse(status_code=429, content={"detail": USAGE_LIMIT_DETAIL})
    return JSONResponse(status_code=503, content={"detail": NO_MODEL_DETAILS[error.capability]})


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/tickets/classification")
def classify_ticket(ticket: TicketInput) -> Classification:
    return classification.classify(ticket, language_model)


def _chunk_event(text: str) -> str:
    return f"data: {json.dumps({'chunk': text}, ensure_ascii=False)}\n\n"


def _end_event(ticket_id: str) -> str:
    return f"event: end\ndata: {json.dumps({'ticket_id': ticket_id}, ensure_ascii=False)}\n\n"


def _error_event(ticket_id: str, message: str) -> str:
    data = {"ticket_id": ticket_id, "message": message}
    return f"event: error\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _suggestion_events(ticket_id: str, chunks: Iterator[str]) -> Iterator[str]:
    """Enquadra os trechos em SSE. O 200 sai antes do primeiro trecho: toda falha vira `event: error`, e o stream termina.

    Antes do primeiro trecho a mensagem diz o motivo (sem modelo ou limite de uso); depois dele, ou numa exceção
    inesperada, é a mensagem genérica de geração interrompida.
    """
    started = False
    try:
        for text in chunks:
            started = True
            yield _chunk_event(text)
    except LanguageModelUnavailable as error:
        if started:
            message = STREAM_ERROR_MESSAGE
        elif error.reason == USAGE_LIMIT:
            message = USAGE_LIMIT_DETAIL
        else:
            message = NO_MODEL_DETAILS[suggestion.CAPABILITY]
        yield _error_event(ticket_id, message)
        return
    except Exception:
        logger.exception("Falha inesperada no stream da sugestão de resposta do ticket %s", ticket_id)
        yield _error_event(ticket_id, STREAM_ERROR_MESSAGE)
        return
    yield _end_event(ticket_id)


@app.post("/tickets/reply-suggestion")
def suggest_reply(ticket: TicketInput) -> StreamingResponse:
    # Devolve o 200 sem esperar o primeiro trecho: a espera pelo modelo acontece já dentro do stream.
    return StreamingResponse(
        _suggestion_events(ticket.ticket_id, suggestion.suggest(ticket, language_model)),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/tickets/extraction")
def extract_order_data(ticket: TicketInput) -> OrderData:
    return extraction.extract(ticket, language_model)


@app.post("/reports/topics")
def topics_report(period: PeriodInput) -> TopicsReport:
    return report.topics(period, language_model, ticket_source)
