"""Member C: feature definitions from Rule Language section 2."""
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import cache
from typing import Any, Callable

from shared import Event, Fact, Night, ReadFact

OUT = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")
TRANSFER = ("TRANSFER",)
CASH = ("MFS_CASHOUT",)
CARD = ("CARD_TXN",)
LOGIN = ("LOGIN",)
ACCOUNT = "account_id"
CUSTOMER = "customer.id"
DEVICE = "device_id"
PAYEE = "counterparty.account_id"


def value(event: Event, path: str) -> Any:
    obj = event
    for part in path.split("."):
        if not isinstance(obj, dict):
            return None
        obj = obj.get(part)
    return obj


@dataclass(frozen=True)
class Feature:
    types: tuple[str, ...]
    key: str
    minutes: int | None = None
    aggregate: str = "count"
    field: str = "amount"
    include_current: bool = False
    accepts: Callable[[Event], bool] | None = None


def failed(e):
    return e["success"] is False


FEATURES = {
    "agents_90m": Feature(CASH, ACCOUNT, 90, "distinct", "agent_id", True),
    "bills_20m": Feature(("BILL_PAY",), ACCOUNT, 20),
    "card_max_120m": Feature(CARD, "card_id", 120, "max", include_current=True),
    "card_max_30m": Feature(CARD, "card_id", 30, "max"),
    "cash_count_60m": Feature(CASH, CUSTOMER, 60),
    "cash_max_45m": Feature(CASH, ACCOUNT, 45, "max"),
    "cashouts_10m": Feature(CASH, ACCOUNT, 10),
    "cp_senders_30m": Feature(TRANSFER, PAYEE, 30, "distinct", ACCOUNT, True),
    "cust_amt_60m": Feature(("TRANSFER", "LOGIN"), CUSTOMER, 60, "sum"),
    "dev_big_60m": Feature(("TRANSFER", "MFS_CASHOUT"), DEVICE, 60, accepts=lambda e: e["amount"] >= 10000),
    "dev_fail_30m": Feature(LOGIN, DEVICE, 30, accepts=failed),
    "dev_people_60m": Feature(("LOGIN", "TRANSFER"), DEVICE, 60, "distinct", CUSTOMER),
    "devices_60m": Feature(LOGIN, CUSTOMER, 60, "distinct", DEVICE),
    "failed_25m": Feature(LOGIN, CUSTOMER, 25, accepts=failed),
    "last_memo": Feature(TRANSFER, ACCOUNT, aggregate="latest", field="memo"),
    "last_out_memo": Feature(("TRANSFER", "MFS_CASHOUT"), ACCOUNT, aggregate="latest", field="memo"),
    "last_reset_method": Feature(("PASSWORD_RESET",), CUSTOMER, aggregate="latest", field="method"),
    "mins_since_device_change": Feature(("DEVICE_CHANGE",), CUSTOMER, aggregate="elapsed"),
    "mins_since_fail": Feature(LOGIN, CUSTOMER, aggregate="elapsed", accepts=failed),
    "mins_since_login": Feature(LOGIN, CUSTOMER, aggregate="elapsed", accepts=lambda e: e["success"] is True),
    "mins_since_out": Feature(OUT, ACCOUNT, aggregate="elapsed"),
    "mins_since_reset": Feature(("PASSWORD_RESET",), CUSTOMER, aggregate="elapsed"),
    "mins_since_sim_swap": Feature(("SIM_SWAP",), CUSTOMER, aggregate="elapsed"),
    "new_device": Feature(("DEVICE_CHANGE",), CUSTOMER, aggregate="latest", field="new_device_id"),
    "out_cnt_60m": Feature(OUT, ACCOUNT, 60),
    "out_new_sum_90m": Feature(TRANSFER, ACCOUNT, 90, "sum", accepts=lambda e: value(e, "counterparty.first_seen") is None),
    "out_sum_30m_inc": Feature(OUT, ACCOUNT, 30, "sum", include_current=True),
    "payers_60m": Feature(TRANSFER, PAYEE, 60, "distinct", ACCOUNT),
    "senders_15m": Feature(TRANSFER, PAYEE, 15, "distinct", ACCOUNT, True),
    "senders_to_cp_60m": Feature(TRANSFER, PAYEE, 60, "distinct", ACCOUNT, True),
    "small_card_10m": Feature(CARD, "card_id", 10, accepts=lambda e: e["amount"] <= 100),
    "tr_max_60m": Feature(TRANSFER, ACCOUNT, 60, "max"),
}
for name, minutes in [("card_30m", 30), ("card_cnt_5m", 5), ("card_count_10m", 10), ("card_txn_15m", 15)]:
    FEATURES[name] = Feature(CARD, "card_id", minutes)
for minutes in (20, 30, 45, 60):
    FEATURES[f"failed_logins_{minutes}m"] = Feature(LOGIN, CUSTOMER, minutes, accepts=failed)
for minutes in (10, 15, 20, 25, 30):
    FEATURES[f"out_count_{minutes}m"] = Feature(OUT, ACCOUNT, minutes)
for minutes in (15, 30, 60, 90):
    FEATURES[f"out_sum_{minutes}m"] = Feature(OUT, ACCOUNT, minutes, "sum")


def measure(spec: Feature, night: Night, event: Event, now: datetime) -> Fact:
    key = value(event, spec.key)
    if key is None:
        return None
    # All validated timestamps have the same fixed-width Dhaka format.
    cutoff = (now - timedelta(minutes=spec.minutes)).isoformat() if spec.minutes is not None else None

    def candidates():
        if spec.include_current:
            yield event
        yield from reversed(night.history)

    count = total = 0
    largest = None
    distinct = set()
    for prior in candidates():
        if cutoff and prior["ts"] < cutoff:
            break
        if prior["type"] not in spec.types or value(prior, spec.key) != key:
            continue
        if spec.accepts and not spec.accepts(prior):
            continue
        if spec.aggregate == "elapsed":
            return (now - datetime.fromisoformat(prior["ts"])) // timedelta(minutes=1)
        item = value(prior, spec.field)
        if spec.aggregate == "latest":
            return item
        count += 1
        if item is None:
            continue
        if spec.aggregate == "sum":
            total += item
        elif spec.aggregate == "max":
            largest = item if largest is None else max(largest, item)
        elif spec.aggregate == "distinct":
            distinct.add((type(item), item))
    return {"count": count, "sum": total, "max": largest, "distinct": len(distinct)}.get(spec.aggregate)


def make_reader(night: Night, event: Event) -> ReadFact:
    now = datetime.fromisoformat(event["ts"])

    @cache
    def read(name: str) -> Fact:
        if name.startswith("event."):
            return value(event, name[6:])
        if name.startswith("f."):
            spec = FEATURES.get(name[2:])
            return measure(spec, night, event, now) if spec else None
        if name == "account.balance":
            return night.balances[event["account_id"]]
        if name == "txn.hour":
            return now.hour
        if name == "txn.geo_is_home":
            return event["geo"] == event["customer"]["home_geo"] if "geo" in event else None
        if name == "txn.amount_pct_of_monthly_avg":
            return event["amount"] * 100 // max(1, event["customer"]["avg_monthly_out"])
        if event["type"] != "TRANSFER":
            return None
        payee = event["counterparty"]
        if name == "counterparty.is_new":
            return payee["first_seen"] is None
        if name == "counterparty.first_seen_days":
            return (now.date() - date.fromisoformat(payee["first_seen"])).days if payee["first_seen"] else None
        if name == "counterparty.confirmed_fraud":
            return payee["account_id"] in night.fraud_payees
        if name == "counterparty.mins_since_beneficiary_add":
            for prior in reversed(night.history):
                if (prior["type"] == "BENEFICIARY_ADD" and prior["customer"]["id"] == event["customer"]["id"]
                        and prior["beneficiary"]["account_id"] == payee["account_id"]):
                    return (now - datetime.fromisoformat(prior["ts"])) // timedelta(minutes=1)
        return None

    return read
