"""Member B: translate spoken rules, collect read sets, and evaluate matches."""
from typing import Any

from shared import Event, ReadFact, RuleProgram, RuleResult


class RuleEngine:
    def compile(self, ruleset: dict[str, Any]) -> RuleProgram:
        raise NotImplementedError("Member B: compile rules and collect enabled fact names")

    def evaluate(self, program: RuleProgram, event: Event, read_fact: ReadFact) -> RuleResult:
        raise NotImplementedError("Member B: evaluate rules using pre-event facts")
