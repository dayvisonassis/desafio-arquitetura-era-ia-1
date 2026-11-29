import os

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import classification, extraction, report, suggestion
from .gateway import GatewayLanguageModel
from .ports import USAGE_LIMIT, LanguageModelUnavailable
from .schemas import (Classification, OrderData, PeriodInput, ReplySuggestion, TicketInput,
                      TopicsReport)
from .tickets import JsonlTicketSource

TICKETS_FILE = "/data/tickets.jsonl"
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


@app.post("/tickets/reply-suggestion")
def suggest_reply(ticket: TicketInput) -> ReplySuggestion:
    return suggestion.suggest(ticket, language_model)


@app.post("/tickets/extraction")
def extract_order_data(ticket: TicketInput) -> OrderData:
    return extraction.extract(ticket, language_model)


@app.post("/reports/topics")
def topics_report(period: PeriodInput) -> TopicsReport:
    return report.topics(period, language_model, ticket_source)
