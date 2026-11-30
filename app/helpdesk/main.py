import json
import logging
import os
from collections.abc import Iterator

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from . import classification, extraction, report, suggestion
from .gateway import GatewayLanguageModel
from .jobs import InMemoryReportJobs
from .ports import USAGE_LIMIT, USAGE_LIMIT_DETAIL, LanguageModelUnavailable
from .schemas import Classification, OrderData, PeriodInput, TicketInput, TopicsReport
from .tickets import JsonlTicketSource

logger = logging.getLogger("uvicorn.error")

TICKETS_FILE = "/data/tickets.jsonl"
STATUS_RETRY_AFTER = "5"
STREAM_ERROR_MESSAGE = "A geração foi interrompida"
NO_MODEL_DETAILS = {
    classification.CAPABILITY: "Classificação indisponível: nenhum modelo disponível no momento",
    suggestion.CAPABILITY: "Sugestão indisponível: nenhum modelo disponível no momento",
    report.CAPABILITY: report.UNAVAILABLE_DETAIL,
    extraction.CAPABILITY: "Extração indisponível: nenhum modelo com a precisão exigida está disponível",
}

app = FastAPI(title="Helpdesk")
# A F3 roda fora da conexão (assíncrona): não está presa aos 30 s da borda e ganha um timeout maior.
language_model = GatewayLanguageModel(
    os.environ["HELPDESK_GATEWAY_URL"],
    os.environ["HELPDESK_GATEWAY_KEY"],
    timeouts={report.CAPABILITY: 50},
)
ticket_source = JsonlTicketSource(TICKETS_FILE)
jobs = InMemoryReportJobs()


@app.exception_handler(LanguageModelUnavailable)
def language_model_unavailable(request: Request, error: LanguageModelUnavailable) -> JSONResponse:
    logger.warning("Sem modelo para %s (%s)", error.capability, error.reason, exc_info=error.__cause__)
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
        logger.warning("Sem modelo para %s (%s)", error.capability, error.reason, exc_info=error.__cause__)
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


@app.post("/reports/topics", status_code=202)
def request_topics_report(period: PeriodInput) -> Response:
    job_id = report.start(period, language_model, ticket_source, jobs)
    return Response(
        status_code=202,
        headers={"Location": f"/reports/topics/status/{job_id}", "Retry-After": STATUS_RETRY_AFTER},
    )


@app.get("/reports/topics/status/{job_id}")
def topics_report_status(job_id: str) -> Response:
    job = jobs.find(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Relatório não encontrado")
    if job.state == "done":
        return Response(status_code=303, headers={"Location": f"/reports/topics/{job_id}"})
    if job.state == "failed":
        return JSONResponse({"state": "failed", "reason": job.reason})
    content = {"state": job.state} if job.progress is None else {"state": job.state, "progress": job.progress}
    return JSONResponse(content, headers={"Retry-After": STATUS_RETRY_AFTER})


@app.get("/reports/topics/{job_id}")
def topics_report_result(job_id: str) -> TopicsReport:
    job = jobs.find(job_id)
    if job is None or job.report is None:
        raise HTTPException(status_code=404, detail="Relatório não encontrado ou ainda não está pronto")
    return job.report
