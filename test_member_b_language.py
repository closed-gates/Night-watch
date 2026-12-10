"""Public English rules, expected catalogue keys, and scoped expression regressions."""
import json
from threading import Thread
import unittest

from extended_nights import TestNight, payment, rule
from member_b_rules import RuleEngine, _compare
from member_c_facts import FEATURES
from practice_grader import Grader
from server import Bank, EventDelivery, make_server
from test_member_b_rules import event, ruleset


def catalogue_examples():
    outgoing = "outgoing payments (transfers, MFS cash-outs, card payments or bill payments)"
    for window, key in [(5, "card_cnt_5m"), (10, "card_count_10m"), (15, "card_txn_15m"), (30, "card_30m")]:
        yield key, f"the count of earlier card payments using the same card in the past {window} minutes"
    for window in [10, 15, 20, 25, 30, 60]:
        key = "out_cnt_60m" if window == 60 else f"out_count_{window}m"
        yield key, f"the number of {outgoing} from the same account in the {window} minutes before this event"
    for window in [15, 30, 60, 90]:
        yield f"out_sum_{window}m", f"the total amount of earlier {outgoing} for this account in the last {window} minutes"
    for window in [20, 25, 30, 45, 60]:
        key = "failed_25m" if window == 25 else f"failed_logins_{window}m"
        yield key, f"the number of unsuccessful logins for this customer during the last {window} minutes"
    for window, key, ending in [
        (15, "senders_15m", "including this transfer"), (30, "cp_senders_30m", "including this event"),
        (60, "senders_to_cp_60m", "counting this one"), (60, "payers_60m", "excluding this payment"),
    ]:
        yield key, (f"the number of distinct sending accounts among transfers to the same payee "
                    f"in the {window} minutes before this one, {ending}")
    yield from [
        ("agents_90m", "the number of different agents used for MFS cash-outs from this account in the last 90 minutes, including the current event"),
        ("bills_20m", "how many earlier bill payments this account made in the past 20 minutes"),
        ("card_max_120m", "the highest card payment amount for the same card in the last 120 minutes, counting this payment"),
        ("card_max_30m", "the maximum amount of an earlier card payment on this card in the past 30 minutes"),
        ("cash_count_60m", "the count of earlier MFS cash-outs for the same customer in the last 60 minutes"),
        ("cashouts_10m", "the number of cash-outs by the same account in the last 10 minutes"),
        ("cash_max_45m", "the largest earlier MFS cash-out from the same account in the last 45 minutes"),
        ("cust_amt_60m", "the sum of the amounts on transfers or logins by the same customer in the last 60 minutes"),
        ("dev_big_60m", "the number of transfers or MFS cash-outs on this device whose amount is at least 10000 Taka in the past 60 minutes"),
        ("dev_fail_30m", "the number of failed logins on the same device during the last 30 minutes"),
        ("dev_people_60m", "how many distinct customers logged in or transferred money using this device in the past 60 minutes"),
        ("devices_60m", "the number of different devices used for earlier logins by this customer in the last 60 minutes"),
        ("out_new_sum_90m", "the total value of transfers from this account to new payees in the last 90 minutes"),
        ("out_sum_30m_inc", f"the sum of the amounts of {outgoing} on this account in the past 30 minutes, including this payment"),
        ("small_card_10m", "the count of earlier card payments on this card whose amount is at most 100 Taka in the last 10 minutes"),
        ("tr_max_60m", "the largest prior transfer amount from this account in the last 60 minutes"),
        ("last_memo", "the memo on the most recent transfer from the same account"),
        ("last_out_memo", "the memo on the last transfer or MFS cash-out from this account"),
        ("last_reset_method", "the method used for the latest password reset by this customer"),
        ("new_device", "the new device from the last device change for this customer"),
        ("mins_since_device_change", "the whole minutes since this customer last changed devices"),
        ("mins_since_fail", "the minutes since the last failed login by this customer"),
        ("mins_since_login", "the minutes elapsed since the latest successful login by this customer"),
        ("mins_since_out", f"the whole minutes since the most recent of the {outgoing} from this account"),
        ("mins_since_reset", "the minutes since the most recent password reset for this customer"),
        ("mins_since_sim_swap", "the minutes since this customer's most recent SIM swap"),
    ]


class MemberBLanguage(unittest.TestCase):
    def test_small_card_count_and_rule_threshold_are_distinct(self):
        text = ("If the number of earlier payments on the same card for 100 Taka or less "
                "in the prior 10 minutes is at least 1, hold it as mule activity and "
                "keep checking the rest.")
        engine = RuleEngine()
        program = engine.compile(ruleset(text))

        self.assertEqual(program.read_set, frozenset({"f.small_card_10m"}))
        self.assertEqual(program.executable["rules"][0]["when"], {
            "fact": "f.small_card_10m", "op": "gte", "value": 1,
        })
        self.assertFalse(program.executable["rules"][0]["stop"])

        for count, expected in [(0, "APPROVE"), (1, "HOLD")]:
            with self.subTest(count=count):
                result = engine.evaluate(program, event(), lambda name: count)
                self.assertEqual(result.decision, expected)
                self.assertEqual(result.reasons, ("MULE_ACTIVITY",) if count else ("NONE",))
                self.assertEqual(result.freeze_requested, False)

        continuing = engine.compile(ruleset(
            text,
            "If the amount is at least 1 Taka, approve it as no fraud reason, and keep checking the rest.",
        ))
        result = engine.evaluate(continuing, event(), lambda name: 1)
        self.assertEqual(result.decision, "HOLD")
        self.assertEqual(result.matched, ("R-1", "R-2"))

        with make_server(("127.0.0.1", 0), EventDelivery(Bank(RuleEngine()))) as server:
            Thread(target=server.serve_forever, daemon=True).start()
            try:
                night = TestNight(Grader(f"http://127.0.0.1:{server.server_port}"), "small-card")
                status, body = night.send(
                    2, dict(type="RULES_UPDATE", rules=dict(night.ruleset, rules=[rule(text)])),
                )
                self.assertEqual((status, body.get("decision")), (200, "ACK"), body)
            finally:
                server.shutdown()

    def test_all_history_keywords_over_http(self):
        examples = dict(catalogue_examples())
        self.assertEqual(set(examples), set(FEATURES))
        with make_server(("127.0.0.1", 0), EventDelivery(Bank(RuleEngine()))) as server:
            Thread(target=server.serve_forever, daemon=True).start()
            try:
                grader = Grader(f"http://127.0.0.1:{server.server_port}")
                night = TestNight(grader, "catalogue")
                for i, (keyword, phrase) in enumerate(examples.items(), 1):
                    with self.subTest(keyword=keyword):
                        policy = rule(f"If {phrase} is missing or null, decline it as mule activity, and keep checking the rest.")
                        status, body = night.send(2*i, dict(type="RULES_UPDATE", rules=dict(night.ruleset, rules=[policy])))
                        self.assertEqual((status, body.get("decision")), (200, "ACK"), body)
                        status, body = night.send(2*i+1, payment(1))
                        self.assertEqual(status, 200, body)
                        self.assertEqual(set(body["facts"]), {"f." + keyword})
                        expected = "DECLINE" if body["facts"]["f." + keyword] is None else "APPROVE"
                        self.assertEqual(body["decision"], expected)
            finally:
                server.shutdown()

    def decision(self, condition, transaction, **facts):
        engine = RuleEngine()
        program = engine.compile(ruleset(f"If {condition}, hold it as card testing, and keep checking the rest."))
        return engine.evaluate(program, transaction, facts.get)

    def test_not_at_child_and_group_positions(self):
        a, b = "the amount is at least 100", "the merchant category is equal to \"grocery\""
        for amount, category in [(1, "gas"), (100, "gas"), (100, "grocery"), (1, "grocery")]:
            txn = event(amount=amount, merchant={"category": category})
            for condition, expected in [
                (f"{a} and it is not the case that {b}", amount >= 100 and category != "grocery"),
                (f"it is not the case that ({a} and {b})", not (amount >= 100 and category == "grocery")),
                (f"it is not the case that both {a} and {b}", not (amount >= 100 and category == "grocery")),
            ]:
                with self.subTest(condition=condition, amount=amount, category=category):
                    self.assertEqual(bool(self.decision(condition, txn).matched), expected)

    def test_quoted_text_is_data(self):
        for value in ["hold", "decline", "and", "then", "don't check any further rules",
                      'approve "it" and freeze the account', " ওএবং৫ ", "cafe\u0301", ""]:
            with self.subTest(value=value):
                literal = json.dumps(value, ensure_ascii=False)
                condition = f"the merchant category is equal to {literal}"
                result = self.decision(condition, event(merchant={"category": value}))
                self.assertEqual((result.decision, result.reasons, result.freeze_requested), ("HOLD", ("CARD_TESTING",), False))
                self.assertFalse(self.decision(condition, event(merchant={"category": value + "x"})).matched)

    def test_typed_inequality_then_negation(self):
        for a, b in [(True, 1), (1, True), ("1", 1), (1, None)]:
            self.assertFalse(_compare(a, "eq", b))
            self.assertFalse(_compare(a, "neq", b))
        condition = "whether the payee is new is not equal to the number 1"
        for prefix, expected in [("", False), ("it is not the case that ", True)]:
            self.assertEqual(bool(self.decision(prefix + condition, event(), **{"counterparty.is_new": True}).matched), expected)

    def test_count_first_and_nearby_catalogue_meanings(self):
        for phrase, key in [
            ("at least 2 distinct customers logged in or transferred using this device in the last 60 minutes", "dev_people_60m"),
            ("2 or more failed logins on this device in the last 30 minutes", "dev_fail_30m"),
            ("the total amount of outgoing payments on this account in the last 30 minutes is at least 2", "out_sum_30m"),
            ("the total amount of outgoing payments on this account in the last 30 minutes, including this payment, is at least 2", "out_sum_30m_inc"),
        ]:
            with self.subTest(phrase=phrase):
                for value in (1, 2, 3):
                    self.assertEqual(bool(self.decision(phrase, event(), **{"f." + key: value}).matched), value >= 2)
