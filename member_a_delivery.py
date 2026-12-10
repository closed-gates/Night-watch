"""Member A's request validation and per-night delivery coordinator."""
import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, date
from threading import Condition, Lock

from shared import Night, OrderedBank, Reply

FIELDS = {
    "SESSION_START": "config", "SESSION_END": "", "RULES_UPDATE": "rules",
    "ANALYST_VERDICT": "ref_seq verdict", "BENEFICIARY_ADD": "customer beneficiary",
    "BILL_PAY": "customer account_id amount biller_category",
    "CARD_TXN": "customer account_id amount card_id merchant entry_mode",
    "DEVICE_CHANGE": "customer old_device_id new_device_id",
    "LOGIN": "customer device_id geo success", "SIM_SWAP": "customer",
    "MFS_CASHOUT": "customer account_id amount agent_id geo",
    "PASSWORD_RESET": "customer device_id method",
    "REMITTANCE_IN": "customer account_id amount source_country",
    "SALARY_CREDIT": "customer account_id amount source",
    "TRANSFER": "customer account_id amount rail device_id geo counterparty",
}
BLOCKS = {
    "config": "night_start night_end hold_capacity_per_hour gap_timeout_ms accounts rules",
    "customer": "id segment age_band account_age_days last_active_days avg_monthly_out home_geo",
    "merchant": "id category country", "beneficiary": "account_id bank name",
    "counterparty": "account_id bank name first_seen",
    "default": "decision reason",
}
ENUM = {
    "segment": "STUDENT SALARIED BUSINESS ELDERLY EXPAT_FAMILY GENERAL",
    "age_band": "18-25 26-35 36-45 46-59 60+", "rail": "NPSB BEFTN RTGS INTERNAL",
    "entry_mode": "ONLINE POS", "verdict": "FRAUD LEGIT", "decision": "APPROVE HOLD DECLINE",
    "reason": "ACCOUNT_TAKEOVER MULE_ACTIVITY SOCIAL_ENGINEERING_SCAM CARD_TESTING DORMANT_REACTIVATION NONE",
}
POSITIVE = {"seq", "ref_seq", "amount", "gap_timeout_ms"}
NONNEGATIVE = {"account_age_days", "last_active_days", "avg_monthly_out", "balance", "hold_capacity_per_hour"}


def require(condition):
    if not condition:
        raise ValueError("INVALID_FIELD")


def validate(obj, fields):
    require(type(obj) is dict)
    for key in fields.split():
        if key not in obj or (obj[key] is None and key != "first_seen"):
            raise ValueError("MISSING_FIELD")
        value = obj[key]
        if key in BLOCKS:
            validate(value, BLOCKS[key])
        elif key == "rules" and fields != "version default rules":
            validate(value, "version default rules")
        elif key in {"accounts", "rules"}:
            require(type(value) is list)
            for row in value:
                validate(row, "account_id customer_id balance" if key == "accounts" else "id priority enabled text")
        elif key in POSITIVE | NONNEGATIVE | {"priority"}:
            require(type(value) is int)
            require(key not in POSITIVE or value > 0)
            require(key not in NONNEGATIVE or value >= 0)
        elif key in {"enabled", "success"}:
            require(type(value) is bool)
        elif key == "first_seen":
            if value is not None:
                require(type(value) is str and re.fullmatch(r"\d{4}-\d\d-\d\d", value))
                date.fromisoformat(value)
        else:
            require(type(value) is str)
            if key in ENUM:
                require(value in ENUM[key].split())
            if key in {"ts", "received_at", "night_start", "night_end"}:
                require(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+06:00", value))
                datetime.fromisoformat(value)


@dataclass
class Session:
    owners: dict
    gap: float
    night: Night = field(default_factory=Night)
    condition: Condition = field(default_factory=Condition)
    next_seq: int = 1
    pending: dict = field(default_factory=dict)
    completed: dict = field(default_factory=dict)
    deadline: float | None = None


class EventDelivery:
    def __init__(self, bank: OrderedBank):
        self.bank = bank
        self.sessions = {}
        self.lock = Lock()

    def submit(self, payload):
        if not isinstance(payload, dict):
            return Reply(400, {"error": "MALFORMED_JSON"})
        try:
            validate(payload, "session_id seq type ts received_at")
            kind = payload["type"]
            if kind not in FIELDS:
                return Reply(400, {"error": "UNKNOWN_TYPE"})
            validate(payload, FIELDS[kind])
            if kind in {"TRANSFER", "MFS_CASHOUT"}:
                require(payload.get("memo") is None or isinstance(payload["memo"], str))
            require(payload["received_at"] >= payload["ts"])
            seq = payload["seq"]
            if kind == "SESSION_START":
                require(seq == 1)
                config = payload["config"]
                require(config["night_end"] >= config["night_start"])
                owners = {a["account_id"]: a["customer_id"] for a in config["accounts"]}
                require(len(owners) == len(config["accounts"]) == len(set(owners.values())))
        except ValueError as exc:
            code = "MISSING_FIELD" if str(exc) == "MISSING_FIELD" else "INVALID_FIELD"
            return Reply(400, {"error": code})

        with self.lock:
            session = self.sessions.get(payload["session_id"])
            if session is None:
                if kind != "SESSION_START":
                    return Reply(400, {"error": "UNKNOWN_SESSION"})
                session = Session(owners, config["gap_timeout_ms"] / 1000)
                self.sessions[payload["session_id"]] = session

        fingerprint = json.dumps(
            {key: value for key, value in payload.items() if key != "received_at"},
            sort_keys=True, separators=(",", ":"),
        )
        with session.condition:
            if seq in session.completed:
                previous, reply = session.completed[seq]
                return reply if fingerprint == previous else Reply(409, {"error": "PAYLOAD_MISMATCH"})
            if seq < session.next_seq:
                return Reply(409, {"error": "STALE_SEQ"})
            if seq in session.pending and session.pending[seq] != fingerprint:
                return Reply(409, {"error": "PAYLOAD_MISMATCH"})
            if "amount" in FIELDS[kind].split():
                if payload["account_id"] not in session.owners or (
                    kind == "TRANSFER" and payload["rail"] == "INTERNAL"
                    and payload["counterparty"]["account_id"] not in session.owners
                ):
                    return Reply(400, {"error": "UNKNOWN_ACCOUNT"})
                if session.owners[payload["account_id"]] != payload["customer"]["id"]:
                    return Reply(400, {"error": "INVALID_FIELD"})
            session.pending[seq] = fingerprint
            while seq != session.next_seq:
                if seq in session.completed:
                    return session.completed[seq][1]
                if session.next_seq in session.pending:
                    session.condition.wait()
                    continue
                if session.deadline is None:
                    session.deadline = time.monotonic() + session.gap
                remaining = session.deadline - time.monotonic()
                if remaining > 0:
                    session.condition.wait(remaining)
                else:
                    session.next_seq = min(session.pending)
                    session.deadline = None
                    session.condition.notify_all()
            reply = self.bank.process_ordered(session.night, payload)
            session.completed[seq] = fingerprint, reply
            del session.pending[seq]
            session.next_seq += 1
            session.deadline = None
            session.condition.notify_all()
            return reply
