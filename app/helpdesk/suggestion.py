from collections.abc import Iterator

from .ports import LanguageModel
from .schemas import TicketInput

CAPABILITY = "helpdesk-suggest"


def suggest(ticket: TicketInput, language_model: LanguageModel) -> Iterator[str]:
    yield from language_model.stream(CAPABILITY, "suggest", ticket.text)
