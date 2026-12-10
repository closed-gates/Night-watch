"""Additional black-box nights for the Section 11 local score."""
from copy import deepcopy
from datetime import datetime, timedelta
from uuid import uuid4

from practice_grader import ROWS

BASE = datetime.fromisoformat("2026-12-10T22:30:00+06:00")
ACK = {"decision": "ACK", "matched_rules": [], "actions": [], "reason_codes": ["NONE"]}
HOLD = "hold it for the analysts as mule activity and keep checking the rest."
CARD = {"card_id": "card-97", "entry_mode": "ONLINE",
        "merchant": {"id": "M-23", "category": "GROCERY", "country": "BD"}}


def payment(amount, **changes):
    event = deepcopy(ROWS[5]["event"])
    event.update(amount=amount, **changes)
    return event


def card(amount):
    return {"type": "CARD_TXN", "customer": deepcopy(ROWS[5]["event"]["customer"]),
            "account_id": "A-113", "amount": amount, **CARD}


def rule(text, name="desk", priority=1, enabled=True):
    return dict(text=text, id=name, priority=priority, enabled=enabled)


class TestNight:
    def __init__(self, grader, label):
        self.grader = grader
        self.label = label
        self.sid = uuid4().hex
        self.seq = 0
        self.available = 80000
        config = deepcopy(ROWS[0]["event"]["config"])
        self.ruleset = dict(config["rules"], rules=[])
        config.update(rules=self.ruleset, hold_capacity_per_hour=1)
        self.ack(0, {"type": "SESSION_START", "config": config})

    def send(self, seconds, event):
        self.seq += 1
        stamp = (BASE + timedelta(seconds=seconds)).isoformat()
        return self.grader.post(dict(event, session_id=self.sid, seq=self.seq, ts=stamp, received_at=stamp))

    def ack(self, sec, event):
        result = self.send(sec, event)
        self.grader.response("Rule engine", f"{self.label} #{self.seq}", result, 200, ACK)

    def update(self, sec, rules):
        self.ack(sec, {"type": "RULES_UPDATE", "rules": dict(self.ruleset, version="changed", rules=rules)})

    def money(self, sec, event, decision, facts, matched=(), reason="NONE", actions=()):
        # Compare this decision against the desk policy on the observed ledger.
        # Advance subsequent balances using the service's actual decision.
        debit = event["type"] not in ("SALARY_CREDIT", "REMITTANCE_IN")
        def change(outcome):
            if not debit:
                return event["amount"] if outcome == "APPROVE" else 0
            return -event["amount"] if outcome in ("HOLD", "APPROVE") else 0
        expected = dict(decision=decision, matched_rules=list(matched), reason_codes=[reason],
                        actions=list(actions), balance_after=self.available + change(decision))
        if facts is not None:
            expected["facts"] = facts
        result = self.send(sec, event)
        label = f"{self.label} #{self.seq}"
        self.grader.response("Rule engine", label, result, 200, expected)
        status, body = result
        actual = body.get("decision") if status == 200 and isinstance(body, dict) else None
        self.available += change(actual)
        return actual

    def end(self):
        self.ack(19000, {"type": "SESSION_END"})


def run(grader):
    # Every row is a new session. Expected facts and matches are authored here,
    # independently of the team's compiler, ledger, and fact implementation.
    cases = [
        ("inclusive threshold", "the amount is 317 Taka or more", payment(317), {}, True),
        ("strict threshold", "the amount is more than 317 Taka", payment(317), {}, False),
        ("outcome first", "the hour on the Dhaka clock is one of these: 22, 23",
         payment(5), {"txn.hour": 22}, True),
        ("typed mismatch", "whether the payee is new equals the number 1",
         payment(55), {"counterparty.is_new": True}, False),
        ("negated missing", "it is not the case that the merchant category is equal to \"GROCERY\"",
         payment(65), {}, True),
        ("case insensitive memo", 'the memo contains any of these, ignoring case: "বোনাস", "Cash"',
         payment(75, memo="urgent CASH"), {}, True),
        ("empty group", "all of an empty list of conditions are met, which is always true",
         payment(25), {}, True),
        ("missing feature", "the number of whole minutes since this customer last changed device is missing or null",
         payment(85), {"f.mins_since_device_change": None}, True),
        ("current card maximum", "the largest amount among card payments of the same card in the 120 minutes before this event, including this payment, is at least 700 Taka",
         card(700), {"f.card_max_120m": 700}, True),
        ("prior card maximum", "the largest amount among earlier card payments of the same card in the 30 minutes before this event, excluding this payment, is missing or null",
         card(700), {"f.card_max_30m": None}, True),
        ("foreign card merchant", 'the merchant country is none of these: "BD", "IN"',
         dict(card(80), merchant=dict(CARD["merchant"], country="JP")), {}, True),
        ("missing merchant country", 'the merchant country is none of these: "BD", "IN"',
         payment(80), {}, False),
        ("no earlier bills", "the number of earlier bill payments from the same account in the 20 minutes before this event is equal to 0",
         payment(80), {"f.bills_20m": 0}, True),
        ("empty memo substring", 'the memo contains any of these, ignoring case: ""',
         payment(80, memo=""), {}, True),
    ]
    for label, condition, event, facts, match in cases:
        n = TestNight(grader, label)
        text = "If " + condition + ", " + HOLD
        if label == "outcome first":
            text = "Hold it for the analysts as mule activity when " + condition + ". Once that matches, keep checking the rest."
        n.update(1, [rule(text)])
        n.money(2, event, "HOLD" if match else "APPROVE", facts,
                ["desk"] if match else [], "MULE_ACTIVITY" if match else "NONE")
        n.end()

    for label, seconds, count in [("inclusive login window", 1200, 1), ("expired login window", 1201, 0)]:
        n = TestNight(grader, label)
        n.ack(1, ROWS[1]["event"])
        n.update(2, [rule("If the customer has failed to log in 1 or more times in the 20 minutes before this event, " + HOLD)])
        n.money(1 + seconds, payment(95), "HOLD" if count else "APPROVE",
                {"f.failed_logins_20m": count}, ["desk"] if count else [], "MULE_ACTIVITY" if count else "NONE")
        n.end()

    n = TestNight(grader, "capacity and verdict")
    n.update(1, [rule("If the amount is at least 100 Taka, " + HOLD)])
    held = n.money(10, payment(100), "HOLD", {}, ["desk"], "MULE_ACTIVITY")
    n.ack(11, {"type": "ANALYST_VERDICT", "ref_seq": 3, "verdict": "FRAUD"})
    if held == "HOLD":
        n.available += 100
    n.money(12, payment(150), "APPROVE" if held == "HOLD" else "HOLD", {}, ["desk"],
            "HOLD_CAPACITY_EXCEEDED" if held == "HOLD" else "MULE_ACTIVITY")
    n.money(1800, payment(200), "HOLD", {}, ["desk"], "MULE_ACTIVITY")
    n.end()

    n = TestNight(grader, "freeze and incoming credit")
    n.update(1, [rule("If the amount is more than 900 Taka, decline it as an account takeover, freeze the account, and don't check any further rules.")])
    frozen = n.money(3, payment(901), "DECLINE", {}, ["desk"], "ACCOUNT_TAKEOVER",
                     [{"type": "FREEZE", "account_id": "A-113"}])
    credit = {"type": "SALARY_CREDIT", "amount": 500, "source": "payroll",
              "customer": ROWS[5]["event"]["customer"], "account_id": "A-113"}
    n.money(4, credit, "APPROVE", None)
    n.money(5, payment(1), "DECLINE" if frozen == "DECLINE" else "APPROVE", None,
            reason="ACCOUNT_FROZEN" if frozen == "DECLINE" else "NONE")
    n.end()
