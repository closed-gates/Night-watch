"""Section 11 practice grader. Run locally or pass a service base URL."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
from threading import Thread
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

from server import make_server, EventDelivery, Bank, RuleEngine

WEIGHTS = {"Facts & features": 18, "Rule engine": 14, "Concurrency": 12,
           "Out-of-order": 12, "Consequences": 12, "Ledger": 10, "Idempotency": 9,
           "Validation": 7, "Isolation": 6}
FIXTURE = json.loads(Path(__file__).with_name("Night_Watch_Night_0.json").read_text())
ROWS = FIXTURE["deliveries"]


class Grader:
    def __init__(self, url):
        self.url = url.rstrip("/")
        self.results = {key: [] for key in WEIGHTS}
        self.failures = []

    def post(self, event):
        data = event if isinstance(event, bytes) else json.dumps(event).encode()
        try:
            with urlopen(Request(self.url + "/decide", data, {"Content-Type": "application/json"}), timeout=8) as r:
                return r.status, json.load(r)
        except HTTPError as exc:
            try:
                return exc.code, json.load(exc)
            except ValueError:
                return exc.code, {}
        except (OSError, ValueError, URLError):
            return 0, {}

    def check(self, group, label, actual, expected):
        passed = type(actual) is type(expected) and actual == expected
        self.results[group].append(passed)
        if not passed:
            self.failures.append(f"{group} / {label}: expected {expected!r}, got {actual!r}")

    def response(self, group, label, result, status, body):
        actual_status, actual = result
        self.check(group, label + " status", actual_status, status)
        actual = actual if isinstance(actual, dict) else {}
        for key, value in body.items():
            if key == "facts":
                facts = actual.get(key)
                facts = facts if isinstance(facts, dict) else {}
                for fact, expected in value.items():
                    self.check("Facts & features", label + " " + fact, facts.get(fact, "<absent>"), expected)
            elif key != "explanation":
                dim = "Ledger" if key == "balance_after" and group == "Rule engine" else group
                self.check(dim, label + " " + key, actual.get(key), value)

    def clarified_rules_and_retries(self, events):
        opening = deepcopy(events[0])
        sid = opening["session_id"] + "-retry"
        opening["session_id"] = sid
        ruleset = opening["config"]["rules"]
        ruleset["rules"] = []
        ack = ROWS[0]["body"]
        self.response("Rule engine", "retry night start", self.post(opening), 200, ack)

        # Input order differs from evaluation order. Two rules share each winning decision.
        rules = [
            ("card", 4, 500, "decline it as card testing, and don't check any further rules"),
            ("review", 1, 1, "hold it as mule activity, and keep checking the rest"),
            ("allow", 3, 1, "approve it with no fraud reason, and keep checking the rest"),
            ("ato", 2, 500, "decline it as an account takeover, and keep checking the rest"),
            ("scam", 5, 1, "hold it as a social engineering scam, and keep checking the rest"),
        ]
        update = dict(events[4], session_id=sid, seq=2, rules=dict(ruleset, rules=[
            dict(id=name, priority=priority, enabled=True,
                 text=f"If the amount is at least {threshold} Taka, {outcome}.")
            for name, priority, threshold, outcome in rules
        ]))
        small = dict(events[5], session_id=sid, seq=3, amount=100)
        retry = dict(small, received_at="2026-12-10T23:20:08+06:00")
        with ThreadPoolExecutor(2) as pool:
            first = pool.submit(self.post, small)
            second = pool.submit(self.post, retry)
            time.sleep(.04)  # Deliver both copies before the preceding rules update.
            self.response("Rule engine", "install mixed rules", self.post(update), 200, ack)
            original = first.result()
            self.check("Idempotency", "overlapping retimed copy", second.result(), original)
        balance = opening["config"]["accounts"][0]["balance"]
        self.response("Rule engine", "hold wins over approve", original, 200, {
            "decision": "HOLD", "matched_rules": ["review", "allow", "scam"],
            "reason_codes": ["MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM"], "actions": [],
            "balance_after": balance - 100,
        })
        if original[0] == 200 and isinstance(original[1], dict) and original[1].get("decision") in ("HOLD", "APPROVE"):
            balance -= 100
        next_stamp = "2026-12-10T23:21:00+06:00"
        large = dict(small, seq=4, amount=500, ts=next_stamp, received_at=next_stamp)
        self.response("Rule engine", "decline wins and stops", self.post(large), 200, {
            "decision": "DECLINE", "matched_rules": ["review", "ato", "allow", "card"],
            "reason_codes": ["ACCOUNT_TAKEOVER", "CARD_TESTING"], "actions": [],
            "balance_after": balance,
        })
        later = dict(events[6], session_id=sid, seq=5, type="RULES_UPDATE", rules=ruleset)
        self.response("Rule engine", "clear mixed rules", self.post(later), 200, ack)
        replay = dict(retry, received_at="2026-12-10T23:30:05+06:00")
        self.check("Idempotency", "retimed copy after rules changed", self.post(replay), original)
        changed = dict(replay, counterparty=dict(replay["counterparty"], name="Different payee"))
        self.response("Idempotency", "retimed copy with changed payee", self.post(changed),
                      409, {"error": "PAYLOAD_MISMATCH"})
        end_stamp = "2026-12-11T03:59:59+06:00"
        self.response("Rule engine", "retry night end",
                      self.post(dict(events[6], session_id=sid, seq=6, ts=end_stamp, received_at=end_stamp)),
                      200, ack)

    def run(self):
        with urlopen(self.url + "/health", timeout=90) as r:
            if json.load(r) != {"status": "ok"}:
                raise RuntimeError("health check failed")
        events = [deepcopy(row["event"]) for row in ROWS]
        sid = uuid4().hex
        for event in events:
            event["session_id"] = sid
        def practice(i, group="Rule engine"):
            result = self.post(events[i])
            self.response(group, f"Night 0 seq {i+1}", result, ROWS[i]["status"], ROWS[i]["body"])
            return result
        practice(0)
        practice(1)
        with ThreadPoolExecutor(2) as pool:
            fourth = pool.submit(self.post, events[3])
            time.sleep(.04)
            practice(2, "Out-of-order")
            self.response("Out-of-order", "early SIM swap", fourth.result(), 200, ROWS[3]["body"])
        practice(4)
        original = practice(5)
        self.check("Idempotency", "replayed transfer", self.post(events[5]), original)
        self.response("Idempotency", "conflicting copy", self.post(dict(events[5], amount=1)),
                      409, {"error": "PAYLOAD_MISMATCH"})
        practice(6)
        self.clarified_rules_and_retries(events)

        start = deepcopy(events[0])
        start["session_id"] = sid + "-rush"
        start["config"]["rules"]["rules"] = []
        self.post(start)
        debit = dict(events[5], session_id=start["session_id"], amount=10000)
        def rush(seq):
            stamp = f"2026-12-10T23:20:{seq:02d}+06:00"
            return self.post(dict(debit, seq=seq, ts=stamp, received_at=stamp))
        with ThreadPoolExecutor(30) as pool:
            replies = list(pool.map(rush, range(2, 32)))
        available = 80000
        for i, (status, body) in enumerate(replies):
            body = body if isinstance(body, dict) else {}
            self.check("Concurrency", f"rush {i} status", status, 200)
            self.check("Concurrency", f"rush {i} balance", body.get("balance_after"), available - 10000 if available >= 10000 else available)
            self.check("Concurrency", f"rush {i} decision", body.get("decision"), "APPROVE" if available >= 10000 else "DECLINE")
            if status == 200 and body.get("decision") in ("APPROVE", "HOLD"):
                available -= 10000

        start["session_id"] = sid + "-gap"
        self.post(start)
        debit.update(session_id=start["session_id"], seq=3)
        for bad, code in [(b"{", "MALFORMED_JSON"), (dict(debit, amount=False), "INVALID_FIELD"),
                          (dict(debit, account_id="A-absent"), "UNKNOWN_ACCOUNT"),
                          (dict(debit, session_id="unknown-"+sid), "UNKNOWN_SESSION"),
                          ({k:v for k,v in debit.items() if k != "customer"}, "MISSING_FIELD")]:
            self.response("Validation", code, self.post(bad), 400, {"error": code})
        begin = time.monotonic()
        status, body = self.post(debit)
        self.check("Out-of-order", "gap waited", time.monotonic()-begin >= 1.49, True)
        self.check("Isolation", "new night status", status, 200)
        self.check("Isolation", "fresh balance", body.get("balance_after") if isinstance(body, dict) else None, 70000)
        self.response("Out-of-order", "late missing slot", self.post(dict(debit, seq=2)), 409, {"error": "STALE_SEQ"})

        # An independently labelled fraud night. If the first attack succeeds,
        # the same payee tries again. Legitimate holds/declines incur a penalty.
        fraud_id = sid + "-fraud"
        opening = deepcopy(events[0])
        opening["config"]["accounts"][0]["balance"] = 150000
        self.post(dict(opening, session_id=fraud_id))
        honest_time = "2026-12-10T22:35:00+06:00"
        status, honest = self.post(dict(events[5], session_id=fraud_id, seq=2, amount=50000,
                                        ts=honest_time, received_at=honest_time))
        for event in events[1:5]:
            self.post(dict(event, seq=event["seq"] + 1, session_id=fraud_id))
        saved = -75000 if status == 200 and isinstance(honest, dict) and honest.get("decision") in ("HOLD", "DECLINE") else 0
        def stopped(seq, amount):
            stamp = f"2026-12-10T23:21:{seq:02d}+06:00"
            status, body = self.post(dict(events[5], seq=seq, session_id=fraud_id,
                                          ts=stamp, received_at=stamp, amount=amount))
            return status == 200 and isinstance(body, dict) and body.get("decision") in ("HOLD", "DECLINE")
        if stopped(7, 15000):  # legitimate, but the desk rules hold it
            saved -= 22500
        if stopped(8, 50000):
            saved += 50000
        elif stopped(9, 10000):
            saved += 10000
        self.results["Consequences"].append(max(0, min(1, saved / 27500)))
        print(f"Synthetic fraud night saved {saved:g} Taka (reference 27500).")

    def report(self):
        total = 0
        for group, weight in WEIGHTS.items():
            values = self.results[group]
            marks = weight * sum(values) / len(values) if values else 0
            print(f"{group:18} {marks:6.2f} / {weight}")
            total += marks
        print(f"Local score        {total:6.2f} / 100")
        for line in self.failures:
            print(line)
        return total


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", nargs="?", help="HTTPS or local base URL")
    parser.add_argument("--extended", action="store_true", help="also score additional specification-based nights")
    args = parser.parse_args()
    server = None
    if not args.url:
        server = make_server(("127.0.0.1", 0), EventDelivery(Bank(RuleEngine())))
        Thread(target=server.serve_forever, daemon=True).start()
    try:
        grader = Grader(args.url or f"http://127.0.0.1:{server.server_port}")
        grader.run()
        if args.extended:
            from extended_nights import run
            run(grader)
        raise SystemExit(0 if grader.report() >= 99.999999 else 1)
    finally:
        if server:
            server.shutdown()
            server.server_close()
