"""Contracts shared by delivery (A), rules (B), and banking (C)."""
from dataclasses import dataclass, field
from typing import Any, Callable, Literal, Protocol, TypedDict

EventType = Literal[
    "SESSION_START", "RULES_UPDATE", "SESSION_END", "LOGIN", "DEVICE_CHANGE",
    "SIM_SWAP", "PASSWORD_RESET", "BENEFICIARY_ADD", "SALARY_CREDIT",
    "REMITTANCE_IN", "TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY",
    "ANALYST_VERDICT",
]
Decision = Literal["APPROVE", "HOLD", "DECLINE"]
Fact = str | int | bool | None
ReadFact = Callable[[str], Fact]


class Event(TypedDict):
    """Validated envelope. Type-specific JSON fields are accessed by their handler."""
    session_id: str
    seq: int
    type: EventType
    ts: str
    received_at: str


@dataclass(frozen=True)
class Reply:
    status: int
    body: dict[str, Any]


@dataclass(frozen=True)
class RuleProgram:
    """B owns the executable representation. C uses read_set for response facts."""
    executable: object
    read_set: frozenset[str]  # enabled built-ins and features, excluding event.*


@dataclass(frozen=True)
class RuleResult:
    decision: Decision
    reasons: tuple[str, ...]
    matched: tuple[str, ...]
    freeze_requested: bool


class CompilationFailed(Exception):
    """B raises this on an untranslatable ruleset. C handles start/update fallback."""


class Rules(Protocol):
    def compile(self, ruleset: dict[str, Any]) -> RuleProgram: ...
    def evaluate(self, program: RuleProgram, event: Event, read_fact: ReadFact) -> RuleResult: ...


@dataclass
class Night:
    """C's per-session state. A separately owns ordering, waiters and reply cache."""
    balances: dict[str, int] = field(default_factory=dict)
    history: list[Event] = field(default_factory=list)
    program: RuleProgram | None = None
    fallback: RuleResult = field(default_factory=lambda: RuleResult("APPROVE", ("NONE",), (), False))
    hold_capacity: int = 0
    holds_by_hour: dict[str, int] = field(default_factory=dict)
    open_holds: set[int] = field(default_factory=set)
    frozen: set[str] = field(default_factory=set)
    fraud_payees: set[str] = field(default_factory=set)
    transfers_and_holds: dict[int, Event] = field(default_factory=dict)


class OrderedBank(Protocol):
    def process_ordered(self, night: Night, event: Event) -> Reply: ...


class Delivery(Protocol):
    def submit(self, payload: dict[str, Any]) -> Reply: ...
