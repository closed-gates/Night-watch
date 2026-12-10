"""Member C: ordered event handling, balances, holds, verdicts, history and facts."""
from member_c_facts import OUT, make_reader
from shared import CompilationFailed, Event, Night, Reply, RuleResult, Rules


# §7.2–7.7: delivery retains the original payload for replay comparisons.
# Only documented fields for this type may enter history or reach a rule.
_ENVELOPE = {"session_id", "seq", "type", "ts", "received_at"}
_FIELDS = {
    "SESSION_START": "config", "RULES_UPDATE": "rules", "SESSION_END": "",
    "ANALYST_VERDICT": "ref_seq verdict", "BENEFICIARY_ADD": "customer beneficiary",
    "BILL_PAY": "customer account_id amount biller_category",
    "CARD_TXN": "customer account_id amount card_id merchant entry_mode",
    "DEVICE_CHANGE": "customer old_device_id new_device_id",
    "LOGIN": "customer device_id geo success",
    "MFS_CASHOUT": "customer account_id amount agent_id geo memo",
    "PASSWORD_RESET": "customer device_id method",
    "REMITTANCE_IN": "customer account_id amount source_country",
    "SALARY_CREDIT": "customer account_id amount source", "SIM_SWAP": "customer",
    "TRANSFER": "customer account_id amount rail device_id geo counterparty memo",
}
_ALLOWED = {kind: _ENVELOPE.union(names.split()) for kind, names in _FIELDS.items()}
_BLOCKS = {
    "customer": {"id", "segment", "age_band", "account_age_days", "last_active_days",
                 "avg_monthly_out", "home_geo"},
    "counterparty": {"account_id", "bank", "name", "first_seen"},
    "beneficiary": {"account_id", "bank", "name"},
    "merchant": {"id", "category", "country"},
}


def banking_event(payload: Event) -> Event:
    event = {k: payload[k] for k in _ALLOWED[payload["type"]] if k in payload}
    for block, keys in _BLOCKS.items():
        if block in event:
            event[block] = {k: v for k, v in event[block].items() if k in keys}
    return event


def ack() -> Reply:
    return Reply(200, {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []})


def credit_destination(night: Night, event: Event) -> None:
    if event["type"] == "TRANSFER" and event["rail"] == "INTERNAL":
        night.balances[event["counterparty"]["account_id"]] += event["amount"]


def settle(night: Night, verdict: Event) -> None:
    seq = verdict["ref_seq"]
    original = night.transfers_and_holds.get(seq)
    if original is None:
        return
    fraud = verdict["verdict"] == "FRAUD"
    if fraud and original["type"] == "TRANSFER":
        night.fraud_payees.add(original["counterparty"]["account_id"])
    if seq in night.open_holds:
        night.open_holds.remove(seq)
        if fraud:
            night.balances[original["account_id"]] += original["amount"]
        else:
            credit_destination(night, original)


class Bank:
    def __init__(self, rules: Rules):
        self.rules = rules

    def process_ordered(self, night: Night, event: Event) -> Reply:
        event = banking_event(event)
        kind = event["type"]
        reply = ack()
        if kind in ("SESSION_START", "RULES_UPDATE"):
            if kind == "SESSION_START":
                config = event["config"]
                night.balances = {a["account_id"]: a["balance"] for a in config["accounts"]}
                night.hold_capacity = config["hold_capacity_per_hour"]
                ruleset = config["rules"]
                default = ruleset["default"]
                night.fallback = RuleResult(default["decision"], (default["reason"],), (), False)
            else:
                ruleset = event["rules"]
            try:
                night.program = self.rules.compile(ruleset)
            except CompilationFailed:
                reply = Reply(422, {"error": "COMPILATION_FAILED"})
        elif kind == "ANALYST_VERDICT":
            settle(night, event)
        elif kind in OUT or kind in ("SALARY_CREDIT", "REMITTANCE_IN"):
            reply = self._money(night, event)
        night.history.append(event)
        return reply

    def _money(self, night: Night, event: Event) -> Reply:
        source = event["account_id"]
        amount = event["amount"]
        facts = {}
        actions = []
        incoming = event["type"] in ("SALARY_CREDIT", "REMITTANCE_IN")
        if incoming:
            result = RuleResult("APPROVE", ("NONE",), (), False)
        elif source in night.frozen:
            result = RuleResult("DECLINE", ("ACCOUNT_FROZEN",), (), False)
        elif night.balances[source] < amount:
            result = RuleResult("DECLINE", ("INSUFFICIENT_FUNDS",), (), False)
        elif night.program is None:
            result = night.fallback
        else:
            read = make_reader(night, event)
            facts = {name: read(name) for name in night.program.read_set}
            result = self.rules.evaluate(night.program, event, read)

        hour = event["ts"][:13]  # Dhaka date and hour, including nights spanning midnight
        if result.decision == "HOLD":
            used = night.holds_by_hour.get(hour, 0)
            if used >= night.hold_capacity:
                result = RuleResult("APPROVE", ("HOLD_CAPACITY_EXCEEDED",), result.matched, False)
            else:
                night.holds_by_hour[hour] = used + 1
                night.open_holds.add(event["seq"])
        if result.decision == "DECLINE" and result.freeze_requested:
            night.frozen.add(source)
            actions.append({"type": "FREEZE", "account_id": source})
        if incoming:
            night.balances[source] += amount
        elif result.decision in ("APPROVE", "HOLD"):
            night.balances[source] -= amount
            if result.decision == "APPROVE":
                credit_destination(night, event)
        if event["type"] == "TRANSFER" or result.decision == "HOLD":
            night.transfers_and_holds[event["seq"]] = event
        basis = ", ".join(result.matched or result.reasons)
        explanation = f"{result.decision} for {amount} Taka ({basis})."
        if "HOLD_CAPACITY_EXCEEDED" in result.reasons:
            explanation += " Hourly analyst capacity was exhausted."
        if facts:
            explanation += " Facts: " + ", ".join(f"{key}={val}" for key, val in sorted(facts.items()))
        return Reply(200, {
            "decision": result.decision,
            "reason_codes": [code for code in result.reasons if code != "NONE"] or ["NONE"],
            "matched_rules": list(result.matched), "actions": actions,
            "balance_after": night.balances[source], "facts": facts, "explanation": explanation,
        })
