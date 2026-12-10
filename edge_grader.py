"""Run the full local practice rubric plus fresh HTTP edge cases: python edge_grader.py [base_url]."""
import argparse
from copy import deepcopy
from datetime import timedelta
from threading import Thread
from uuid import uuid4

from extended_nights import ACK, BASE, TestNight, card, payment, rule, run as extended
from practice_grader import Grader, ROWS


def country_lists(grader):
    # Columns are expected matches for BD, JP, GB, and a transfer with no merchant.
    cases = [
        ('one of these: "bd", "JP", or "GB"', (False, True, True, False)),
        ('none of these: "GB" or "BD"', (False, True, False, False)),
        ("one of an empty list of values, which is never true", (False, False, False, False)),
        ("none of an empty list of values, which is always true", (True, True, True, False)),
    ]
    for condition, expected in cases:
        n = TestNight(grader, f"merchant {condition}")
        n.update(1, [rule(f"If the merchant's country is {condition}, "
                          "decline it as card testing, and keep checking the rest.")])
        events = [card(37) for _ in range(3)]
        for event, country in zip(events, ("BD", "JP", "GB")):
            event["merchant"] = dict(event["merchant"], country=country)
        for second, (event, match) in enumerate(zip([*events, payment(37)], expected), 2):
            n.money(second, event, "DECLINE" if match else "APPROVE", {},
                    ("desk",) if match else (), "CARD_TESTING" if match else "NONE")
        n.end()


def bills_across_accounts(grader):
    opening = deepcopy(ROWS[0]["event"])
    sid = uuid4().hex
    config = opening["config"]
    config["rules"]["rules"] = []
    alice = config["accounts"][0]
    bob = dict(account_id="A-202", customer_id="C-202", balance=25000)
    config["accounts"].append(bob)
    balances = {a["account_id"]: a["balance"] for a in config["accounts"]}
    grader.response("Rule engine", "two accounts open", grader.post(dict(opening, session_id=sid)), 200, ACK)

    def envelope(seq, seconds, event):
        stamp = (BASE + timedelta(seconds=seconds)).isoformat()
        return dict(event, session_id=sid, seq=seq, ts=stamp, received_at=stamp)

    def money(seq, seconds, owner, kind, amount, count=None, match=False):
        event = payment(amount)
        if kind == "BILL_PAY":
            event = dict(type=kind, customer=event["customer"], amount=amount, biller_category="GAS")
        source = owner["account_id"]
        event.update(account_id=source, customer=dict(event["customer"], id=owner["customer_id"]))
        payload = envelope(seq, seconds, event)
        result = grader.post(payload)
        grader.response("Rule engine", f"{kind} #{seq} on {source}", result, 200, dict(
            decision="DECLINE" if match else "APPROVE", actions=[],
            matched_rules=["bills"] if match else [], reason_codes=["MULE_ACTIVITY" if match else "NONE"],
            facts={} if count is None else {"f.bills_20m": count},
            balance_after=balances[source] - (0 if match else amount),
        ))
        status, body = result
        if status == 200 and isinstance(body, dict) and body.get("decision") in ("APPROVE", "HOLD"):
            balances[source] -= amount
        return payload, result

    first, original = money(2, 5, alice, "BILL_PAY", 31)
    retry = dict(first, received_at=(BASE + timedelta(seconds=6)).isoformat())
    grader.check("Idempotency", "bill replay before rule installation", grader.post(retry), original)
    grader.response("Idempotency", "changed bill amount", grader.post(dict(retry, amount=32)),
                    409, {"error": "PAYLOAD_MISMATCH"})
    money(3, 7, bob, "BILL_PAY", 11)
    money(4, 10, alice, "BILL_PAY", 17)
    policy = rule("If the number of earlier bill payments from the same account in the 20 minutes "
                  "before this event is 2 or more, decline it as mule activity, and keep checking the rest.", "bills")
    update = dict(type="RULES_UPDATE", rules=dict(config["rules"], version="bills-v2", rules=[policy]))
    grader.response("Rule engine", "install bill rule mid-night", grader.post(envelope(5, 11, update)), 200, ACK)
    invalid = envelope(6, 100, payment(3, account_id="A-unknown"))
    grader.response("Validation", "invalid attempt leaves seq 6 available", grader.post(invalid),
                    400, {"error": "UNKNOWN_ACCOUNT"})
    money(6, 100, bob, "TRANSFER", 3, count=1)
    money(7, 1205, alice, "BILL_PAY", 19, count=2, match=True)  # First bill exactly 20 minutes old.
    money(8, 1206, alice, "TRANSFER", 9, count=2, match=True)  # First expired, declined bill counts.
    money(9, 1211, alice, "TRANSFER", 7, count=1)
    money(10, 1212, bob, "TRANSFER", 2, count=0)
    grader.response("Rule engine", "bill night end", grader.post(envelope(11, 19000, {"type": "SESSION_END"})), 200, ACK)


def verdict_after_decline(grader):
    n = TestNight(grader, "analyst verdict on a declined transfer")
    n.update(1, [rule("If the amount is at least 1000 Taka, decline it as card testing, "
                      "and keep checking the rest.")])
    n.money(2, payment(1001), "DECLINE", {}, ("desk",), "CARD_TESTING")
    verdict = dict(type="ANALYST_VERDICT", ref_seq=3, verdict="FRAUD")
    n.ack(3, verdict)
    n.ack(4, verdict)
    n.update(5, [rule("If the payee is confirmed fraudulent, decline it as mule activity, "
                      "and keep checking the rest.")])
    n.money(6, payment(1), "DECLINE", {"counterparty.confirmed_fraud": True}, ("desk",), "MULE_ACTIVITY")
    other = payment(1)
    other["counterparty"]["account_id"] = "X-other"
    n.money(7, other, "APPROVE", {"counterparty.confirmed_fraud": False})
    n.end()


def score(url):
    grader = Grader(url)
    grader.run()
    extended(grader)
    before = sum(map(len, grader.results.values()))
    previous_failures = len(grader.failures)
    country_lists(grader)
    bills_across_accounts(grader)
    verdict_after_decline(grader)
    added = sum(map(len, grader.results.values())) - before
    missed = len(grader.failures) - previous_failures
    print(f"Additional edge checks passed: {added - missed}/{added}")
    return 0 if grader.report() >= 99.999999 else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", nargs="?", help="running service; omit to start a temporary local server")
    args = parser.parse_args()
    if args.url:
        raise SystemExit(score(args.url))
    from server import Bank, EventDelivery, RuleEngine, make_server

    with make_server(("127.0.0.1", 0), EventDelivery(Bank(RuleEngine()))) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            raise SystemExit(score(f"http://127.0.0.1:{server.server_port}"))
        finally:
            server.shutdown()
