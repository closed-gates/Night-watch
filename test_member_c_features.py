"""Independent examples from the keyword table, Rule Language pp. 11–15."""
import unittest
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta

from member_c_facts import FEATURES, make_reader
from shared import Night


NOW = datetime.fromisoformat("2026-12-11T00:02:00+06:00")


def event(kind, age=0, **fields):
    return dict(type=kind, ts=(NOW - timedelta(seconds=age)).isoformat(), **fields)


# The observed event is always a payment. The earlier event may be a login,
# device change, or another payment. Use different agents/senders/amounts so
# counting the current event changes the result whenever the table requires it.
TRANSFER = event("TRANSFER", amount=17, account_id="a", customer={"id": "u"},
                 counterparty={"account_id": "p", "first_seen": None}, device_id="d")
CARD = event("CARD_TXN", amount=211, account_id="a", card_id="k", customer={"id": "u"})
CASH = event("MFS_CASHOUT", amount=11, account_id="a", agent_id="new", customer={"id": "u"})
BILL = event("BILL_PAY", amount=5, account_id="a", customer={"id": "u"})
TR = dict(TRANSFER, amount=10000, memo="transfer")
SMALL = dict(CARD, amount=100)
OUT = dict(CASH, amount=47, agent_id="old", memo="cash")
SENDER = dict(TR, account_id="b", customer={"id": "v"})
FAIL = event("LOGIN", customer={"id": "u"}, device_id="d", success=False)
SUCCESS = dict(FAIL, success=True)
CHANGE = event("DEVICE_CHANGE", customer={"id": "u"}, new_device_id="phone")
RESET = event("PASSWORD_RESET", customer={"id": "u"}, method="CALL_CENTER")
SWAP = event("SIM_SWAP", customer={"id": "u"})


@dataclass
class Example:
    name: str
    window: int | None
    key: str
    prior: dict
    current: dict
    empty: object
    hit: object


def examples():
    for name, w in [("card_30m", 30), ("card_cnt_5m", 5), ("card_count_10m", 10),
                    ("card_txn_15m", 15), ("small_card_10m", 10)]:
        yield Example(name, w, "card_id", SMALL, CARD, 0, 1)
    yield Example("card_max_120m", 120, "card_id", dict(SMALL, amount=301), CARD, 211, 301)
    yield Example("card_max_30m", 30, "card_id", SMALL, CARD, None, 100)
    for w in (10, 15, 20, 25, 30, 60):
        name = "out_cnt_60m" if w == 60 else f"out_count_{w}m"
        yield Example(name, w, "account_id", SMALL, BILL, 0, 1)
    for w in (15, 30, 60, 90):
        yield Example(f"out_sum_{w}m", w, "account_id", OUT, BILL, 0, 47)
    for w in (20, 25, 30, 45, 60):
        name = "failed_25m" if w == 25 else f"failed_logins_{w}m"
        yield Example(name, w, "customer.id", FAIL, TRANSFER, 0, 1)
    for name, w, empty, hit in [
        ("cp_senders_30m", 30, 1, 2), ("senders_15m", 15, 1, 2),
        ("senders_to_cp_60m", 60, 1, 2), ("payers_60m", 60, 0, 1),
    ]:
        yield Example(name, w, "counterparty.account_id", SENDER, TRANSFER, empty, hit)
    for row in [
        ("agents_90m", 90, "account_id", OUT, CASH, 1, 2),
        ("bills_20m", 20, "account_id", BILL, BILL, 0, 1),
        ("cash_count_60m", 60, "customer.id", OUT, TRANSFER, 0, 1),
        ("cash_max_45m", 45, "account_id", OUT, CASH, None, 47),
        ("cashouts_10m", 10, "account_id", OUT, CASH, 0, 1),
        ("cust_amt_60m", 60, "customer.id", TR, TRANSFER, 0, 10000),
        ("dev_big_60m", 60, "device_id", TR, TRANSFER, 0, 1),
        ("dev_fail_30m", 30, "device_id", FAIL, TRANSFER, 0, 1),
        ("dev_people_60m", 60, "device_id", SENDER, TRANSFER, 0, 1),
        ("devices_60m", 60, "customer.id", FAIL, TRANSFER, 0, 1),
        ("out_new_sum_90m", 90, "account_id", TR, BILL, 0, 10000),
        ("out_sum_30m_inc", 30, "account_id", TR, BILL, 5, 10005),
        ("tr_max_60m", 60, "account_id", TR, TRANSFER, None, 10000),
        ("last_memo", None, "account_id", TR, TRANSFER, None, "transfer"),
        ("last_out_memo", None, "account_id", OUT, TRANSFER, None, "cash"),
        ("last_reset_method", None, "customer.id", RESET, TRANSFER, None, "CALL_CENTER"),
        ("new_device", None, "customer.id", CHANGE, TRANSFER, None, "phone"),
        ("mins_since_device_change", None, "customer.id", CHANGE, BILL, None, 123),
        ("mins_since_fail", None, "customer.id", FAIL, BILL, None, 123),
        ("mins_since_login", None, "customer.id", SUCCESS, BILL, None, 123),
        ("mins_since_out", None, "account_id", BILL, TRANSFER, None, 123),
        ("mins_since_reset", None, "customer.id", RESET, BILL, None, 123),
        ("mins_since_sim_swap", None, "customer.id", SWAP, BILL, None, 123),
    ]:
        yield Example(*row)


def rekey(original, path, replacement):
    result = deepcopy(original)
    obj = result
    *parents, leaf = path.split(".")
    for parent in parents:
        obj = obj[parent]
    if replacement is None:
        del obj[leaf]
    else:
        obj[leaf] = replacement
    return result


class FeatureContract(unittest.TestCase):
    def test_catalogue_at_boundaries_and_across_groups(self):
        cases = list(examples())
        self.assertEqual(len(cases), 49)
        self.assertEqual({c.name for c in cases}, set(FEATURES))
        for c in cases:
            age = c.window * 60 if c.window else 123 * 60 + 59
            past = dict(c.prior, ts=(NOW - timedelta(seconds=age)).isoformat())
            scenarios = [
                ("empty", [], c.current, c.empty),
                ("hit", [past], c.current, c.hit),
                ("other group", [rekey(past, c.key, "different")], c.current, c.empty),
                ("missing past key", [rekey(past, c.key, None)], c.current, c.empty),
                ("missing current key", [past], rekey(c.current, c.key, None), None),
            ]
            if c.window:
                outside = dict(past, ts=(NOW - timedelta(seconds=age+1)).isoformat())
                scenarios.append(("one second outside", [outside], c.current, c.empty))
            for label, history, current, expected in scenarios:
                with self.subTest(feature=c.name, case=label):
                    read = make_reader(Night(history=history), current)
                    self.assertEqual(read("f." + c.name), expected)

    def test_filters_and_aggregations_with_competing_events(self):
        history = [TR, dict(TR, amount=9999, counterparty={"account_id": "p", "first_seen": "2026-01-01"}),
                   SENDER, SENDER, SMALL, dict(SMALL, amount=101), OUT, OUT, BILL, FAIL, SUCCESS]
        night = Night(history=[dict(e, ts=(NOW - timedelta(seconds=len(history)-i)).isoformat())
                               for i, e in enumerate(history)])
        for current, expected in [
            (TRANSFER, {"dev_big_60m": 3, "dev_people_60m": 2, "dev_fail_30m": 1,
                        "devices_60m": 1, "cust_amt_60m": 19999, "failed_25m": 1,
                        "out_new_sum_90m": 10000, "out_count_10m": 7,
                        "out_sum_30m": 10000 + 9999 + 100 + 101 + 47 + 47 + 5,
                        "payers_60m": 2, "senders_15m": 2, "cp_senders_30m": 2,
                        "senders_to_cp_60m": 2, "last_out_memo": "cash"}),
            (CARD, {"small_card_10m": 1, "card_count_10m": 2, "card_max_30m": 101}),
            (CASH, {"agents_90m": 2, "cashouts_10m": 2}),
        ]:
            read = make_reader(night, current)
            for name, answer in expected.items():
                with self.subTest(feature=name):
                    self.assertEqual(read("f." + name), answer)

    def test_latest_memo_with_absent_null_or_empty_value(self):
        for last in ({}, {"memo": None}, {"memo": ""}):
            older = dict(TR, ts=(NOW - timedelta(seconds=2)).isoformat())
            newer = dict(TRANSFER, ts=(NOW - timedelta(seconds=1)).isoformat(), **last)
            read = make_reader(Night(history=[older, newer]), TRANSFER)
            for name in ("last_memo", "last_out_memo"):
                self.assertEqual(read("f." + name), last.get("memo"))

    def test_builtin_facts_and_unsupported_keywords(self):
        night = Night(balances={"a": 2**40}, fraud_payees={"p"})
        customer = {"id": "u", "home_geo": "Dhaka", "avg_monthly_out": 3}
        transfer = dict(TRANSFER, customer=customer, geo="dhaka", amount=2**35)
        earlier = event("BENEFICIARY_ADD", 91, customer=customer, beneficiary={"account_id": "p"})
        later_other_customer = event("BENEFICIARY_ADD", 4, customer={"id": "another"},
                                     beneficiary={"account_id": "p"})
        night.history = [earlier, later_other_customer]
        read = make_reader(night, transfer)
        expected = {"account.balance": 2**40, "txn.hour": 0, "txn.geo_is_home": False,
                    "txn.amount_pct_of_monthly_avg": (2**35 * 100) // 3,
                    "counterparty.is_new": True, "counterparty.first_seen_days": None,
                    "counterparty.confirmed_fraud": True, "counterparty.mins_since_beneficiary_add": 1,
                    "f.out_count_31m": None, "f.risk_score": None}
        for name, answer in expected.items():
            with self.subTest(name=name):
                self.assertEqual(read(name), answer)
                self.assertIs(type(read(name)), type(answer))
        card = make_reader(night, CARD)
        for name in expected:
            if name.startswith("counterparty.") or name == "txn.geo_is_home":
                self.assertIsNone(card(name))
