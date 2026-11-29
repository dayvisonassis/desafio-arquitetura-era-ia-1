import os

from fastapi import FastAPI

from . import classification, extraction, report, suggestion
from .gateway import GatewayLanguageModel
from .schemas import (Classification, OrderData, PeriodInput, ReplySuggestion, TicketInput,
                      TopicsReport)
from .tickets import JsonlTicketSource

TICKETS_FILE = "/data/tickets.jsonl"

app = FastAPI(title="Helpdesk")
language_model = GatewayLanguageModel(os.environ["HELPDESK_GATEWAY_URL"], os.environ["HELPDESK_GATEWAY_KEY"])
ticket_source = JsonlTicketSource(TICKETS_FILE)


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
