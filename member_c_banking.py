"""Member C: ordered event handling, balances, holds, verdicts, history and facts."""
from shared import Event, Night, Reply, Rules


class Bank:
    def __init__(self, rules: Rules):
        self.rules = rules

    def process_ordered(self, night: Night, event: Event) -> Reply:
        # On start/update compile via self.rules. For eligible debits, evaluate
        # against pre-event state before applying any money effect or history entry.
        raise NotImplementedError("Member C: process one ordered event")
