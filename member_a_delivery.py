"""Member A: validation, session isolation, sequencing, replay, and gap timers."""
from typing import Any

from shared import OrderedBank, Reply


class EventDelivery:
    def __init__(self, bank: OrderedBank):
        self.bank = bank

    def submit(self, payload: dict[str, Any]) -> Reply:
        # Validate before consuming seq. Call the bank once per ordered new event.
        # Publish its reply atomically with progress, including compilation failures.
        raise NotImplementedError("Member A: validate, sequence, and dispatch event")
