from .ports import LanguageModel
from .schemas import ReplySuggestion, TicketInput

CAPABILITY = "helpdesk-suggest"


def suggest(ticket: TicketInput, language_model: LanguageModel) -> ReplySuggestion:
    text = language_model.complete(CAPABILITY, "suggest", ticket.text)
    return ReplySuggestion(ticket_id=ticket.ticket_id, suggestion=text)
