"""Bank contract tests. Rule translation and HTTP delivery have independent owners."""
import json
import unittest
from pathlib import Path

from member_c_banking import Bank
from member_c_facts import make_reader
from shared import CompilationFailed, Night, RuleProgram, RuleResult


class FixedRules:
    def __init__(self):
        self.result = RuleResult("HOLD", ("ACCOUNT_TAKEOVER",), ("risk",), False)
        self.names = {"account.balance"}

    def compile(self, ruleset):
        if ruleset.get("fail"):
            raise CompilationFailed()
        return RuleProgram(ruleset, frozenset(self.names))

    def evaluate(self, program, event, read_fact):
        return self.result


class BankingTests(unittest.TestCase):
    def setUp(self):
        self.rules = FixedRules()
        self.bank = Bank(self.rules)
        self.night = Night()
        self.seq = 0
        self.ts = "2026-12-10T23:30:00+06:00"
        self.config = {
            "accounts": [{"account_id": "A", "balance": 100}, {"account_id": "B", "balance": 0}],
            "hold_capacity_per_hour": 1, "rules": {"default": {"decision": "APPROVE", "reason": "NONE"}},
        }
        self.send("SESSION_START", config=self.config)

    def send(self, kind, **kwargs):
        self.seq += 1
        event = dict(session_id="night", seq=self.seq, type=kind, ts=self.ts, received_at=self.ts, **kwargs)
        return self.bank.process_ordered(self.night, event)

    def transfer(self, amount=40):
        return self.send("TRANSFER", account_id="A", amount=amount, rail="INTERNAL",
                         counterparty={"account_id": "B", "first_seen": None}, customer={"id": "c"})

    def test_hold_capture_capacity_rollover_and_refund(self):
        held = self.transfer().body
        self.assertEqual((held["facts"], held["balance_after"]), ({"account.balance": 100}, 60))
        self.send("ANALYST_VERDICT", ref_seq=2, verdict="LEGIT")
        self.send("ANALYST_VERDICT", ref_seq=2, verdict="LEGIT")
        self.assertEqual(self.night.balances, {"A": 60, "B": 40})
        full = self.transfer(10).body
        self.assertEqual((full["decision"], full["reason_codes"], full["matched_rules"]),
                         ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["risk"]))
        self.ts = "2026-12-11T00:00:00+06:00"
        self.assertEqual(self.transfer(50).body["decision"], "HOLD")
        seq = self.seq
        for _ in range(2):
            self.send("ANALYST_VERDICT", ref_seq=seq, verdict="FRAUD")
        self.assertEqual(self.night.balances, {"A": 50, "B": 50})
        self.assertIn("B", self.night.fraud_payees)

    def test_freeze_precedence_incoming_and_nonhold_verdict(self):
        self.rules.result = RuleResult("DECLINE", ("MULE_ACTIVITY",), ("r",), True)
        self.assertEqual(self.transfer().body["actions"], [{"type": "FREEZE", "account_id": "A"}])
        self.assertEqual(self.transfer(101).body["reason_codes"], ["ACCOUNT_FROZEN"])
        self.send("ANALYST_VERDICT", ref_seq=2, verdict="FRAUD")
        for kind in ["REMITTANCE_IN", "SALARY_CREDIT"]:
            self.assertEqual(self.send(kind, account_id="A", amount=5).body["decision"], "APPROVE")
        self.assertEqual(self.night.balances, {"A": 110, "B": 0})
        self.assertIn("B", self.night.fraud_payees)

    def test_compile_failures(self):
        original = self.night.program
        self.assertEqual(self.send("RULES_UPDATE", rules={"fail": True}).status, 422)
        self.assertIs(self.night.program, original)
        self.night = Night()
        self.config["rules"]["fail"] = True
        self.assertEqual(self.send("SESSION_START", config=self.config).status, 422)
        self.assertEqual(self.transfer(101).body["reason_codes"], ["INSUFFICIENT_FUNDS"])
        self.assertEqual(self.transfer(100).body["decision"], "APPROVE")

    def test_practice_responses(self):
        fixture = Path(__file__).resolve().parent.parent / "problem_set" / "Night_Watch_Night_0.json"
        if not fixture.is_file():
            self.skipTest("Practice fixture is distributed separately")
        night = Night()
        self.rules.names = {"f.failed_logins_45m", "f.out_count_10m", "counterparty.is_new",
                            "f.mins_since_sim_swap"}
        self.rules.result = RuleResult("HOLD", ("ACCOUNT_TAKEOVER",), ("R-ATO-03",), False)
        deliveries = json.loads(fixture.read_text(encoding="utf-8"))["deliveries"]
        for row in sorted(deliveries, key=lambda r: r["event"]["seq"]):
            reply = self.bank.process_ordered(night, row["event"])
            self.assertEqual(reply.status, row["status"])
            for key, expected in row["body"].items():
                if key != "explanation":
                    self.assertEqual(reply.body[key], expected, key)

    def test_customer_history_and_payee_scope(self):
        customer = {"id": "c", "avg_monthly_out": 0, "home_geo": "Dhaka"}
        for kind, fields in [
            ("LOGIN", {"success": False, "device_id": "d"}),
            ("LOGIN", {"success": True, "device_id": "d"}),
            ("DEVICE_CHANGE", {"new_device_id": "d"}),
            ("PASSWORD_RESET", {"method": "CALL_CENTER"}),
            ("SIM_SWAP", {}),
            ("BENEFICIARY_ADD", {"beneficiary": {"account_id": "B"}}),
            ("BENEFICIARY_ADD", {"beneficiary": {"account_id": "X"}}),
        ]:
            self.send(kind, customer=customer, **fields)
        self.ts = "2026-12-11T00:00:59+06:00"
        event = dict(type="TRANSFER", account_id="A", amount=10, geo="Dhaka", customer=customer,
                     counterparty={"account_id": "B", "first_seen": "2026-12-10"}, ts=self.ts)
        read = make_reader(self.night, event)
        expected = {"f.failed_logins_45m": 1, "f.devices_60m": 1, "f.new_device": "d",
                    "f.last_reset_method": "CALL_CENTER", "f.mins_since_login": 30,
                    "f.mins_since_reset": 30, "counterparty.mins_since_beneficiary_add": 30,
                    "counterparty.first_seen_days": 1, "counterparty.confirmed_fraud": False,
                    "txn.amount_pct_of_monthly_avg": 1000, "txn.hour": 0, "txn.geo_is_home": True}
        for name, result in expected.items():
            self.assertEqual(read(name), result, name)
        self.send("ANALYST_VERDICT", ref_seq=999, verdict="FRAUD")
        self.assertFalse(self.night.fraud_payees)

    def test_feature_windows_and_missing_values(self):
        self.send("CARD_TXN", account_id="A", amount=150, card_id="k")  # declined for funds
        self.ts = "2026-12-11T00:00:00+06:00"
        current = dict(type="CARD_TXN", account_id="A", amount=230, card_id="k", ts=self.ts)
        read = make_reader(self.night, current)
        self.assertEqual(read("f.card_max_30m"), 150)
        self.assertEqual(read("f.card_max_120m"), 230)
        self.assertEqual(read("f.out_sum_30m_inc"), 380)
        self.assertIsNone(read("f.senders_15m"))
        current["ts"] = "2026-12-11T00:00:01+06:00"
        self.assertIsNone(make_reader(self.night, current)("f.card_max_30m"))

    def test_undocumented_fields_do_not_reach_rules_or_history(self):
        customer = {"id": "c", "home_geo": "Dhaka", "extra": "ignore"}
        self.send("LOGIN", amount=999999, device_id="d", success=True, customer=customer)
        self.rules.names = {"f.cust_amt_60m", "txn.geo_is_home", "f.card_count_10m"}
        self.send("RULES_UPDATE", rules={})
        reply = self.send("BILL_PAY", account_id="A", amount=10, customer=customer,
                          card_id="ghost", geo="Dhaka", extra="ignore").body
        self.assertEqual(reply["facts"], {"f.cust_amt_60m": 0, "txn.geo_is_home": None,
                                         "f.card_count_10m": None})
        self.assertNotIn("extra", self.night.history[-1])
        self.assertNotIn("extra", self.night.history[-1]["customer"])
        self.assertIn("extra", customer)

    def test_all_outgoing_types_and_verdict_outcomes(self):
        for kind in ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"):
            for decision in ("APPROVE", "HOLD", "DECLINE"):
                for verdict in ("LEGIT", "FRAUD"):
                    with self.subTest(kind=kind, decision=decision, verdict=verdict):
                        self.night = Night()
                        self.send("SESSION_START", config=self.config)
                        self.rules.result = RuleResult(decision, ("NONE",), (), False)
                        reply = self.send(kind, account_id="A", amount=100, rail="NPSB",
                                          counterparty={"account_id": "external", "first_seen": None})
                        original = self.seq
                        self.assertEqual(reply.body["balance_after"], 100 if decision == "DECLINE" else 0)
                        for _ in range(2):
                            self.send("ANALYST_VERDICT", ref_seq=original, verdict=verdict)
                        released = decision == "HOLD" and verdict == "FRAUD"
                        remaining = 100 if decision == "DECLINE" or released else 0
                        self.assertEqual(self.night.balances, {"A": remaining, "B": 0})
                        flagged = kind == "TRANSFER" and verdict == "FRAUD"
                        self.assertEqual(self.night.fraud_payees, {"external"} if flagged else set())

    def test_capacity_shared_by_accounts_but_isolated_by_night(self):
        self.send("SALARY_CREDIT", account_id="B", amount=100)
        self.transfer()
        reply = self.send("BILL_PAY", account_id="B", amount=2).body
        self.assertEqual(reply["reason_codes"], ["HOLD_CAPACITY_EXCEEDED"])
        old = self.night
        self.night = Night()
        self.send("SESSION_START", config=self.config)
        self.assertEqual(self.transfer().body["decision"], "HOLD")
        self.assertEqual((old.balances["B"], self.night.balances["B"]), (98, 0))

    def test_zero_capacity_and_cross_customer_fraud_flag(self):
        self.night.hold_capacity = 0
        first = self.transfer().body
        self.assertEqual(first["reason_codes"], ["HOLD_CAPACITY_EXCEEDED"])
        self.assertFalse(self.night.open_holds)
        self.send("ANALYST_VERDICT", ref_seq=self.seq, verdict="FRAUD")
        self.rules.names = {"counterparty.confirmed_fraud"}
        self.send("RULES_UPDATE", rules={})
        reply = self.send("TRANSFER", account_id="B", amount=1, customer={"id": "other"},
                          rail="NPSB", counterparty={"account_id": "B", "first_seen": None})
        self.assertIs(reply.body["facts"]["counterparty.confirmed_fraud"], True)

    def test_failed_start_nonapprove_default_then_successful_update(self):
        self.night = Night()
        self.config["rules"] = {"fail": True, "default": {"decision": "DECLINE", "reason": "CARD_TESTING"}}
        self.assertEqual(self.send("SESSION_START", config=self.config).status, 422)
        self.assertEqual(self.transfer().body["reason_codes"], ["CARD_TESTING"])
        self.send("RULES_UPDATE", rules={})
        self.assertEqual(self.transfer().body["decision"], "HOLD")


if __name__ == "__main__":
    unittest.main()
