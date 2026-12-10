"""Rule-engine checks based on the Night Watch Rule Language and Night 0."""
import unittest

from member_b_rules import RuleEngine, _compare
from shared import CompilationFailed


def ruleset(*texts):
    return {
        "version": "test",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {"id": f"R-{index}", "priority": index, "enabled": True, "text": text}
            for index, text in enumerate(texts, 1)
        ],
    }


def event(**fields):
    customer = {
        "id": "C-1", "segment": "SALARIED", "age_band": "26-35",
        "avg_monthly_out": 30000, "home_geo": "Rajshahi",
        "account_age_days": 1460, "last_active_days": 1,
    }
    counterparty = {
        "account_id": "X-1", "bank": "Eastern Bank", "name": "Rakib Traders",
        "first_seen": None,
    }
    customer.update(fields.pop("customer", {}))
    counterparty.update(fields.pop("counterparty", {}))
    return {
        "session_id": "S-1", "seq": 6, "type": "TRANSFER",
        "ts": "2026-12-10T23:20:00+06:00", "received_at": "2026-12-10T23:20:03+06:00",
        "customer": customer, "account_id": "A-1", "amount": 15000,
        "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka",
        "counterparty": counterparty, "memo": "",
        **fields,
    }


class RuleEngineTest(unittest.TestCase):
    def setUp(self):
        self.engine = RuleEngine()

    def test_night_0_rules_collect_all_enabled_facts_and_hold(self):
        program = self.engine.compile(ruleset(
            "If the customer's latest SIM swap was 60 minutes ago or less, "
            "it's a transfer to a payee this customer has never paid before, "
            "and either the amount is at least 50000 Taka or this account already made "
            "at least 1 outgoing payment (a transfer, MFS cash-out, card payment or bill payment) "
            "in the 10 minutes before this one, decline it as an account takeover, freeze the account, "
            "and don't check any further rules.",
            "If the customer has failed to log in 2 or more times in the 45 minutes before this event, "
            "and their SIM was swapped 60 minutes ago or less, hold it for the analysts as an account takeover, "
            "and keep checking the rest.",
        ))
        self.assertEqual(program.read_set, frozenset({
            "f.mins_since_sim_swap", "counterparty.is_new", "f.out_count_10m", "f.failed_logins_45m",
        }))
        facts = {"f.mins_since_sim_swap": 15, "counterparty.is_new": True,
                 "f.out_count_10m": 0, "f.failed_logins_45m": 2}
        result = self.engine.evaluate(program, event(), facts.get)
        self.assertEqual((result.decision, result.reasons, result.matched, result.freeze_requested),
                         ("HOLD", ("ACCOUNT_TAKEOVER",), ("R-2",), False))

        for amount, earlier_outgoing in [(50000, 0), (15000, 1)]:
            facts.update({"f.mins_since_sim_swap": 60, "counterparty.is_new": True,
                          "f.out_count_10m": earlier_outgoing})
            stopped = self.engine.evaluate(program, event(amount=amount), facts.get)
            self.assertEqual((stopped.decision, stopped.matched, stopped.freeze_requested),
                             ("DECLINE", ("R-1",), True))
        facts["f.mins_since_sim_swap"] = 61
        expired = self.engine.evaluate(program, event(amount=50000), facts.get)
        self.assertEqual(expired.matched, ())

    def test_first_rule_freezes_and_stops_later_matches(self):
        program = self.engine.compile(ruleset(
            "If the customer's SIM was swapped 60 minutes ago or less and the amount is at least 50000 "
            "and a new beneficiary, decline it as an account takeover, freeze the account, "
            "and don't check any further rules.",
            "If the amount is at least 1, hold it as mule activity and keep checking the rest.",
        ))
        result = self.engine.evaluate(
            program,
            event(amount=50000),
            {"f.mins_since_sim_swap": 60, "counterparty.is_new": True}.get,
        )
        self.assertEqual((result.decision, result.matched, result.freeze_requested),
                         ("DECLINE", ("R-1",), True))

    def test_new_night_paraphrase_is_not_hard_coded_to_rule_id(self):
        source = ruleset(
            "When there have been at least 2 failed login attempts in the past 45 minutes "
            "and the customer's SIM swap happened no more than 60 minutes ago, "
            "hold it as account takeover and keep checking the rest."
        )
        source["rules"][0]["id"] = "NIGHT-99-UNRELATED-ID"
        program = self.engine.compile(source)
        result = self.engine.evaluate(
            program, event(), {"f.failed_logins_45m": 2, "f.mins_since_sim_swap": 15}.get
        )
        self.assertEqual(result.matched, ("NIGHT-99-UNRELATED-ID",))
        self.assertEqual(program.read_set,
                         frozenset({"f.failed_logins_45m", "f.mins_since_sim_swap"}))

    def test_nested_conditions_or_group_and_signed_number(self):
        program = self.engine.compile(ruleset(
            "If (the amount is at least -5 and (a new beneficiary or the customer is a salaried customer)), "
            "hold it as an account takeover and keep checking the rest."
        ))
        result = self.engine.evaluate(
            program, event(amount=15000, customer={"segment": "SALARIED"},
                           counterparty={"first_seen": "2026-12-10"}),
            {"counterparty.is_new": False}.get,
        )
        self.assertEqual(result.matched, ("R-1",))

    def test_bangla_digits_and_connectives(self):
        program = self.engine.compile(ruleset(
            "যদি পরিমাণ ৫০০০০ টাকা বা তার বেশি, hold it as card testing and keep checking the rest."
        ))
        result = self.engine.evaluate(program, event(amount=50000), lambda _: None)
        self.assertEqual((result.decision, result.matched), ("HOLD", ("R-1",)))

    def test_other_night_compilation_handles_builtins_lists_and_missing_values(self):
        program = self.engine.compile(ruleset(
            "If the available balance is at least 60000 and the Dhaka clock hour is 23, "
            "and the transaction amount is at least 50 percent of their average monthly outflow, "
            "and the payee is confirmed fraudulent and the payee was first paid 4 days ago, "
            "and the customer added this beneficiary 20 minutes ago or less, "
            "and the event location matches the customer's home city, "
            "and the transfer rail is one of RTGS, INTERNAL and the event memo is missing, "
            "decline it as mule activity and keep checking the rest."
        ))
        self.assertEqual(program.read_set, frozenset({
            "account.balance", "txn.hour", "txn.amount_pct_of_monthly_avg",
            "counterparty.confirmed_fraud", "counterparty.first_seen_days",
            "counterparty.mins_since_beneficiary_add", "txn.geo_is_home",
        }))
        values = {
            "account.balance": 65000, "txn.hour": 23,
            "txn.amount_pct_of_monthly_avg": 50, "counterparty.confirmed_fraud": True,
            "counterparty.first_seen_days": 4, "counterparty.mins_since_beneficiary_add": 15,
            "txn.geo_is_home": True,
        }
        result = self.engine.evaluate(
            program,
            event(rail="RTGS", geo="Rajshahi", memo=None,
                  counterparty={"first_seen": "2026-12-06"}),
            values.get,
        )
        self.assertEqual((result.decision, result.matched), ("DECLINE", ("R-1",)))

    def test_contains_any_accepts_multiple_quoted_values(self):
        program = self.engine.compile(ruleset(
            "If the event memo contains any of \"invest\", \"bonus\" or \"salary\", "
            "hold it as social engineering scam and keep checking the rest."
        ))
        result = self.engine.evaluate(program, event(memo="unexpected BONUS message"), lambda _: None)
        self.assertEqual(result.matched, ("R-1",))

    def test_rule_order_default_and_disabled_rule_reads(self):
        source = ruleset(
            "If the amount is at least 100, hold it as no fraud reason and keep checking the rest.",
            "If the amount is at least 100, hold it as mule activity and keep checking the rest.",
        )
        source["rules"][0]["priority"] = 1
        source["rules"][1]["priority"] = 1
        source["rules"][1]["id"] = "A"
        source["rules"][0]["id"] = "Z"
        source["rules"].append({"id": "off", "priority": 0, "enabled": False,
                                "text": "If the moon is full, decline it as card testing and keep checking the rest."})
        program = self.engine.compile(source)
        result = self.engine.evaluate(program, event(amount=100), lambda _: None)
        self.assertEqual(result.decision, "HOLD")
        self.assertEqual(program.read_set, frozenset())
        self.assertEqual(result.matched, ("A", "Z"))
        self.assertEqual(result.reasons, ("MULE_ACTIVITY", "NONE"))
        defaulted = self.engine.evaluate(program, event(amount=99), lambda _: None)
        self.assertEqual((defaulted.decision, defaulted.reasons, defaulted.matched),
                         ("APPROVE", ("NONE",), ()))

    def test_operator_missing_type_and_unicode_edges(self):
        self.assertTrue(_compare("NPSB", "eq", "NPSB"))
        self.assertFalse(_compare("npsb", "eq", "NPSB"))
        self.assertFalse(_compare(None, "neq", "x"))
        self.assertFalse(_compare(None, "not_in", []))
        self.assertTrue(_compare("x", "not_in", []))
        self.assertTrue(_compare(2, "in", [1, 2]))
        self.assertFalse(_compare(2, "in", []))
        self.assertFalse(_compare(True, "eq", 1))
        self.assertFalse(_compare(1, "eq", True))
        self.assertTrue(_compare(3, "neq", 2))
        self.assertFalse(_compare("1", "gt", 0))
        self.assertTrue(_compare(2, "gt", 1))
        self.assertTrue(_compare(2, "gte", 2))
        self.assertTrue(_compare(1, "lt", 2))
        self.assertTrue(_compare(2, "lte", 2))
        self.assertTrue(_compare("cafe\u0301 shop", "contains_any", ["CAFÉ"]))
        self.assertTrue(_compare(None, "is_missing", "ignored"))
        self.assertTrue(_compare(2**60, "gt", 2**59))
        self.assertFalse(_compare("", "contains_any", []))

    def test_whole_group_not_and_signed_rule_literal(self):
        program = self.engine.compile(ruleset(
            "If it is not the case that (the amount is at least 9007199254740993 and a new beneficiary), "
            "decline it as dormant reactivation and keep checking the rest."
        ))
        result = self.engine.evaluate(
            program, event(amount=15000, counterparty={"first_seen": "2026-12-09"}),
            {"counterparty.is_new": False}.get,
        )
        self.assertEqual(result.matched, ("R-1",))

    def test_six_nested_groups_fail_compile(self):
        with self.assertRaises(CompilationFailed):
            self.engine.compile(ruleset(
                "If ((((((the amount is at least 1)))))), hold it as card testing and keep checking the rest."
            ))

    def test_unsupported_condition_fails_compilation(self):
        with self.assertRaises(CompilationFailed):
            self.engine.compile(ruleset(
                "If the moon is full, decline it as card testing and keep checking the rest."
            ))


if __name__ == "__main__":
    unittest.main()
