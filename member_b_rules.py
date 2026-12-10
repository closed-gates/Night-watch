"""Member B: compile the contest's small English rule language and evaluate it."""
import json
import re
import unicodedata
from typing import Any

from member_b_history import catalogue_key, history_leaves
from member_c_facts import OUT
from shared import CompilationFailed, Event, ReadFact, RuleProgram, RuleResult


# Patterns link desk wording to the rule language's fact keywords. Unrecognized
# conditions fail compilation rather than silently weakening a rule.
_QUOTED = r'"(?:[^"\\]|\\.)*"'
_LITERAL = re.compile(_QUOTED + r"|(?<!\w)'(?:[^'\\]|\\.)*'(?!\w)")
_SEPARATOR = r"\s*(?:,\s*(?:(?:and|or)\s+)?|(?:and|or)\s+)"
_STRING_LIST = (rf"(?:these(?: values)?\s*:\s*)?({_QUOTED}(?:{_SEPARATOR}{_QUOTED})*"
                r"|an empty list of values(?:,\s*which is (?:always|never) true)?)")
_COUNTRY = r"(?:the )?merchant(?:'s|’s)? country is "
_BILLS = (r"(?:the )?(?:number|count) of (?:earlier |prior )?bill payments? "
          r"(?:from|of|on) (?:the |this )?(?:same )?account in the (\d+) minutes? before this (?:event|one) ")
_LEAVES = [
    (_COUNTRY + r"one of " + _STRING_LIST, "event.merchant.country", "in_strings", 1),
    (_COUNTRY + r"(?:none of|not one of) " + _STRING_LIST, "event.merchant.country", "not_in_strings", 1),
    *[(_BILLS + comparison, "f.bills_{N}m", op, (1, 2)) for comparison, op in (
        (r"(?:is (?:equal to )?|equals? )([+-]?\d+)", "eq"),
        (r"is (?:not equal to|something other than) ([+-]?\d+)", "neq"),
        (r"is (?:at least|no less than) ([+-]?\d+)", "gte"),
        (r"is ([+-]?\d+) or more", "gte"),
        (r"is (?:at most|no more than) ([+-]?\d+)", "lte"),
        (r"is ([+-]?\d+) or less", "lte"),
        (r"is more than ([+-]?\d+)", "gt"),
        (r"is less than ([+-]?\d+)", "lt"),
    )],
    (r"(?:the )?amount\s+(?:is\s+)?([+-]?\d+)\s*(?:taka\s+)?or more", "event.amount", "gte", 1),
    (r"(?:the )?amount\s+(?:is\s+)?([+-]?\d+)\s*(?:taka\s+)?or less", "event.amount", "lte", 1),
    (r"(?:the )?amount\s+(?:is\s+)?(?:not equal to|different from)\s+([+-]?\d+)\s*(?:taka|tk)?", "event.amount", "neq", 1),
    (r"(?:the )?amount\s+(?:is\s+)?(?:at least|no less than)\s+([+-]?\d+)\s*(?:taka|tk)?", "event.amount", "gte", 1),
    (r"(?:the )?amount\s+(?:is\s+)?(?:more than|over|greater than|exceeds?)\s+([+-]?\d+)\s*(?:taka|tk)?", "event.amount", "gt", 1),
    (r"(?:the )?amount\s+(?:is\s+)?(?:at most|no more than)\s+([+-]?\d+)\s*(?:taka|tk)?", "event.amount", "lte", 1),
    (r"(?:the )?amount\s+(?:is\s+)?(?:less than|under)\s+([+-]?\d+)\s*(?:taka|tk)?", "event.amount", "lt", 1),
    (r"(?:the )?amount\s+(?:is\s+)?(?:equal to|equals?)\s+([+-]?\d+)\s*(?:taka|tk)?", "event.amount", "eq", 1),
    (r"(?:the )?(?:transaction )?amount (?:is )?(?:at least|no less than) (\d+) percent of (?:the customer's|customer’s|their) (?:average )?monthly outflow", "txn.amount_pct_of_monthly_avg", "gte", 1),
    (r"(?:the )?(?:customer's|customer’s|latest customer)\s+sim (?:was )?swapped\s+(\d+)\s+minutes? ago or less", "f.mins_since_sim_swap", "lte", 1),
    (r"(?:the )?(?:customer's|customer’s|latest customer)\s+sim (?:was )?swapped\s+(\d+)\s+minutes? ago or more", "f.mins_since_sim_swap", "gte", 1),
    (r"(?:the )?(?:customer's|customer’s|latest customer)\s+sim (?:was )?swapped\s+(\d+)\s+minutes? ago", "f.mins_since_sim_swap", "eq", 1),
    (r"(?:the )?(?:customer's|customer’s) (?:latest )?sim swap (?:was )?(\d+)\s+minutes? ago or less", "f.mins_since_sim_swap", "lte", 1),
    (r"(?:the )?(?:customer's|customer’s) (?:latest )?sim swap (?:was )?(\d+)\s+minutes? ago", "f.mins_since_sim_swap", "eq", 1),
    (r"(?:the )?(?:customer's|customer’s|latest customer)\s+sim (?:was )?swapped (?:within|in the last)\s+(\d+)\s+minutes?", "f.mins_since_sim_swap", "lte", 1),
    (r"(?:(?:their|the customer's|the customer’s) )?sim (?:was )?swapped\s+(\d+)\s+minutes? ago or less", "f.mins_since_sim_swap", "lte", 1),
    (r"(?:(?:their|the customer's|the customer’s) )?sim (?:was )?swapped\s+(\d+)\s+minutes? ago", "f.mins_since_sim_swap", "eq", 1),
    (r"(?:the )?(?:customer's|customer’s|their )?sim (?:swap )?(?:happened|occurred|was) no more than (\d+) minutes? ago", "f.mins_since_sim_swap", "lte", 1),
    (r"(?:failed|unsuccessful) logins? (?:in|during) the (\d+) minutes? before this event (?:is|are|was|were) (\d+) or more", "f.failed_logins_{N}m", "gte2", (1, 2)),
    (r"(?:failed|unsuccessful) logins? (?:in|during) the (\d+) minutes? before this event (?:is|are|was|were) (\d+)", "f.failed_logins_{N}m", "eq2", (1, 2)),
    (r"(?:the )?customer has failed to log in (\d+) or more times? in the (\d+) minutes? before this event", "f.failed_logins_{N}m", "gte12", (2, 1)),
    (r"(?:the )?customer has failed to log in (\d+) times? or more in the (\d+) minutes? before this event", "f.failed_logins_{N}m", "gte12", (2, 1)),
    (r"(?:the )?customer has failed to log in (\d+) times? in the (\d+) minutes? before this event", "f.failed_logins_{N}m", "eq12", (2, 1)),
    (r"(?:the )?customer (?:has )?(?:failed|unsuccessfully tried) to log in (\d+) or more times? in the last (\d+) minutes?", "f.failed_logins_{N}m", "gte12", (2, 1)),
    (r"(?:the )?customer (?:has )?(?:failed|unsuccessfully tried) to log in (\d+) or more times? in the past (\d+) minutes?", "f.failed_logins_{N}m", "gte12", (2, 1)),
    (r"(?:there (?:were|have been) )?(?:at least )?(\d+) (?:failed login attempts?|failed logins?) in the (?:last|past) (\d+) minutes?", "f.failed_logins_{N}m", "gte12", (2, 1)),
    (r"(?:the )?(?:number of )?(?:failed login attempts?|failed logins?) in the (?:last|past) (\d+) minutes? (?:is|are|was|were) (\d+) or more", "f.failed_logins_{N}m", "gte2", (1, 2)),
    (r"(?:the )?(?:number of )?(?:failed login attempts?|failed logins?) in the (?:last|past) (\d+) minutes? (?:is|are|was|were) (\d+)", "f.failed_logins_{N}m", "eq2", (1, 2)),
    (r"(?:the )?(?:account|customer) (?:has )?(?:already )?(?:sent|made) (\d+) or more outgoing payments? .*? in the (\d+) minutes? before this one", "f.out_count_{N}m", "gte12", (2, 1)),
    (r"(?:the )?(?:account|customer) (?:has )?(?:already )?(?:sent|made) (\d+) or more outgoing payments? .*? in the last (\d+) minutes?", "f.out_count_{N}m", "gte12", (2, 1)),
    (r"(?:the )?(?:account|customer) (?:has )?(?:already )?(?:sent|made) (\d+) outgoing payments? .*? in the (\d+) minutes? before this one", "f.out_count_{N}m", "eq12", (2, 1)),
    (r"(?:the )?(?:account|customer) (?:has )?(?:already )?(?:sent|made) (?:at least )?(\d+) outgoing payments? .*? in the (\d+) minutes? before this one", "f.out_count_{N}m", "gte12", (2, 1)),
    (r"(?:the )?(?:account|customer) (?:has )?(?:already )?(?:sent|made) (?:at least )?(\d+) outgoing payments? .*? in the last (\d+) minutes?", "f.out_count_{N}m", "gte12", (2, 1)),
    (r"(?:there (?:were|have been) )?(?:at least )?(\d+) (?:earlier )?outgoing payments? .*? in the (?:last|past) (\d+) minutes?", "f.out_count_{N}m", "gte12", (2, 1)),
    (r"(?:the )?customer (?:has )?(?:at least )?(\d+) failed logins? in the (\d+) minutes? before this event", "f.failed_logins_{N}m", "gte12", (2, 1)),
    (r"(?:the )?customer (?:has )?(?:at least )?(\d+) outgoing payments? in the (\d+) minutes? before this (?:one|event)", "f.out_count_{N}m", "gte12", (2, 1)),
    (r"whether (?:the )?payee is new equals the number ([+-]?\d+)", "counterparty.is_new", "eqnumber", 1),
    (r"(?:whether )?(?:the )?payee is new (?:is not equal to|is something other than|does not equal) (?:the number )?([+-]?\d+)", "counterparty.is_new", "neq", 1),
    (r"(?:a )?new beneficiary", "counterparty.is_new", "eqtrue", None),
    (r"beneficiar(?:y|ies) (?:is|are) new", "counterparty.is_new", "eqtrue", None),
    (r"(?:a )?payee (?:that|who|which) (?:the customer )?(?:has )?never (?:paid|sent money) to before", "counterparty.is_new", "eqtrue", None),
    (r"(?:a )?payee (?:the customer )?(?:has )?never (?:paid|sent money) to before", "counterparty.is_new", "eqtrue", None),
    (r"(?:a )?payee they (?:have|had) never paid before", "counterparty.is_new", "eqtrue", None),
    (r"(?:a )?payee (?:this|the) customer (?:has )?never paid before", "counterparty.is_new", "eqtrue", None),
    (r"payee\s+(?:is\s+)?(?:new|first[- ]time)", "counterparty.is_new", "eqtrue", None),
    (r"(?:the )?payee is not new|(?:the )?beneficiary is not new", "counterparty.is_new", "eqfalse", None),
    (r"(?:this )?(?:transaction|event) is a transfer", "event.type", "eqval", "TRANSFER"),
    (r"(?:this )?(?:transaction|event) is (?:an? )?(login|sim swap|password reset|beneficiary add|device change|transfer|mfs cash[- ]out|card payment|bill payment|salary credit|incoming remittance)", "event.type", "eqevent", 1),
    (r"(?:the )?rail is (?:exactly )?([\"'])(.+?)\1", "event.rail", "eqstr", 2),
    (r"(?:the )?rail is not (?:exactly )?([\"'])(.+?)\1", "event.rail", "neqstr", 2),
    (r"(?:the )?segment is (?:exactly )?([\"'])(.+?)\1", "event.customer.segment", "eqstr", 2),
    (r"(?:the )?merchant(?:'s|’s)? category (?:is(?: exactly| equal to)?|equals) ([\"'])(.+?)\1", "event.merchant.category", "eqstr", 2),
    (r"(?:the )?event (?:has )?memo (?:contains|includes) (?:any of )?([\"'])(.+?)\1", "event.memo", "contains_any", 2),
    (r"(?:the )?(?:event )?memo (?:contains|includes) any of (?:these,?\s*ignoring case:\s*)?((?:\"[^\"\n]*\"|'[^'\n]*')(?:\s*(?:,|or|and)\s*(?:\"[^\"\n]*\"|'[^'\n]*'))*)", "event.memo", "contains_any_list", 1),
    (r"(?:the )?available balance is (?:at least|no less than) ([+-]?\d+)", "account.balance", "gte", 1),
    (r"(?:the )?available balance is (?:less than|below) ([+-]?\d+)", "account.balance", "lt", 1),
    (r"(?:the )?event (?:is )?(successful|unsuccessful)", "event.success", "eqsuccess", 1),
    (r"(?:the )?customer (?:is )?(STUDENT|SALARIED|BUSINESS|ELDERLY|EXPAT_FAMILY|GENERAL)", "event.customer.segment", "eqstr", 1),
    (r"(?:the )?customer (?:is|belongs to) (?:a )?(student|salaried|business|elderly|expat family|general) customer?", "event.customer.segment", "segment", 1),
    (r"(?:the )?transfer rail (?:is )?(NPSB|BEFTN|RTGS|INTERNAL)", "event.rail", "eqstr", 1),
    (r"(?:the )?(?:transfer )?rail (?:is )?(?:one of|in) ((?:NPSB|BEFTN|RTGS|INTERNAL)(?:\s*,\s*(?:or\s+)?(?:NPSB|BEFTN|RTGS|INTERNAL))*)", "event.rail", "in", 1),
    (r"(?:the )?(?:transfer )?rail (?:is )?not (?:one of|in) ((?:NPSB|BEFTN|RTGS|INTERNAL)(?:\s*,\s*(?:or\s+)?(?:NPSB|BEFTN|RTGS|INTERNAL))*)", "event.rail", "not_in", 1),
    (r"(?:the )?(?:event )?memo is missing", "event.memo", "is_missing", None),
    (r"(?:the )?(?:event )?memo (?:is )?not present", "event.memo", "is_missing", None),
    (r"(?:the )?customer's home (?:city|district) is missing", "event.customer.home_geo", "is_missing", None),
    (r"(?:the )?merchant country is missing", "event.merchant.country", "is_missing", None),
    (r"(?:the )?merchant category is missing", "event.merchant.category", "is_missing", None),
    (r"(?:the )?number of (?:failed|unsuccessful) logins? in the (20|30|45|60) minutes? before this event (?:is|equals?) (\d+)", "f.failed_logins_{N}m", "eq12", (1, 2)),
    (r"(?:the )?last transfer memo (?:contains|includes) (?:any of )?([\"'])(.+?)\1", "f.last_memo", "contains_any", 2),
    (r"(?:the )?last outgoing memo (?:contains|includes) (?:any of )?([\"'])(.+?)\1", "f.last_out_memo", "contains_any", 2),
    (r"(?:the )?minutes? since (?:the )?(?:latest )?sim swap (?:is|are|equals?) (\d+)", "f.mins_since_sim_swap", "eq", 1),
    (r"(?:the )?minutes? since (?:the )?last failed login (?:is|are|equals?) (\d+)", "f.mins_since_fail", "eq", 1),
    (r"(?:the )?minutes? since (?:the )?last successful login (?:is|are|equals?) (\d+)", "f.mins_since_login", "eq", 1),
    (r"(?:the )?minutes? since (?:the )?last outgoing payment (?:is|are|equals?) (\d+)", "f.mins_since_out", "eq", 1),
    (r"(?:the )?minutes? since (?:the )?last password reset (?:is|are|equals?) (\d+)", "f.mins_since_reset", "eq", 1),
    (r"(?:the )?(?:payee|recipient|counterparty) (?:is )?(?:confirmed fraudulent|a confirmed fraudster)", "counterparty.confirmed_fraud", "eqtrue", None),
    (r"(?:the )?(?:payee|recipient|counterparty) is not (?:confirmed fraudulent|a confirmed fraudster)", "counterparty.confirmed_fraud", "eqfalse", None),
    (r"(?:the )?(?:customer's|customer’s) home (?:city|district) matches? (?:the )?(?:event )?(?:location|geo)", "txn.geo_is_home", "eqtrue", None),
    (r"(?:the )?(?:event )?(?:location|geo) (?:is|matches?) (?:the )?(?:customer's|customer’s) home (?:city|district)", "txn.geo_is_home", "eqtrue", None),
    (r"(?:the )?(?:event )?(?:location|geo) does not match (?:the )?(?:customer's|customer’s) home (?:city|district)", "txn.geo_is_home", "eqfalse", None),
    (r"(?:the )?hour on the Dhaka clock is one of these:\s*((?:\d+\s*(?:,|or|and)\s*)*\d+)", "txn.hour", "in_numbers", 1),
    (r"(?:the )?(?:Dhaka )?clock hour (?:is|equals?) (\d{1,2})", "txn.hour", "eq", 1),
    (r"(?:the )?transaction happened at (\d{1,2}) o'clock in Dhaka", "txn.hour", "eq", 1),
    (r"(?:the )?(?:customer's|customer’s) device was changed (\d+) minutes? ago or less", "f.mins_since_device_change", "lte", 1),
    (r"(?:the )?number of whole minutes since this customer last changed device is missing or null", "f.mins_since_device_change", "is_missing", None),
    (r"(?:failed logins?|unsuccessful logins?) in the last (\d+) minutes? (?:is|are) (\d+) or more", "f.failed_logins_{N}m", "gte2", (1, 2)),
    (r"(?:failed logins?|unsuccessful logins?) in the last (\d+) minutes? (?:is|are) (\d+)", "f.failed_logins_{N}m", "eq2", (1, 2)),
    (r"(?:the )?(?:customer )?(\d+) or more card payments? .*? in the (\d+) minutes? before this event", "f.card_count_{N}m", "gte12", (2, 1)),
    (r"(?:the )?(?:account|customer) (\d+) or more (?:outgoing )?transactions? .*? in the (\d+) minutes? before this event", "f.out_count_{N}m", "gte12", (2, 1)),
    (r"(?:the )?(?:payee|counterparty) was first paid (\d+) days? ago", "counterparty.first_seen_days", "eq", 1),
    (r"(?:the )?(?:customer )?added this (?:payee|beneficiary) (\d+) minutes? ago or less", "counterparty.mins_since_beneficiary_add", "lte", 1),
    (r"(?:the )?largest earlier transfer in the last (\d+) minutes? (?:is|was) ([+-]?\d+)", "f.tr_max_{N}m", "eq", (1, 2)),
    (r"(?:the )?largest amount among card payments of the same card in the 120 minutes before this event, including this payment, is at least ([+-]?\d+)(?: taka| tk)?", "f.card_max_120m", "gte", 1),
    (r"(?:the )?largest amount among earlier card payments of the same card in the 30 minutes before this event, excluding this payment, is missing or null", "f.card_max_30m", "is_missing", None),
]

_EVENT_TYPES = {
    "login": "LOGIN", "sim swap": "SIM_SWAP", "password reset": "PASSWORD_RESET",
    "beneficiary add": "BENEFICIARY_ADD", "device change": "DEVICE_CHANGE",
    "transfer": "TRANSFER", "mfs cash-out": "MFS_CASHOUT", "mfs cash out": "MFS_CASHOUT",
    "card payment": "CARD_TXN", "bill payment": "BILL_PAY", "salary credit": "SALARY_CREDIT",
    "incoming remittance": "REMITTANCE_IN",
}
_REASONS = {
    "account takeover": "ACCOUNT_TAKEOVER", "mule activity": "MULE_ACTIVITY",
    "social engineering scam": "SOCIAL_ENGINEERING_SCAM", "card testing": "CARD_TESTING",
    "dormant reactivation": "DORMANT_REACTIVATION", "no fraud reason": "NONE",
}
def _get_path(value: Any, path: str) -> Any:
    for part in path.split("."):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


def _same_type(left: Any, right: Any) -> bool:
    return type(left) is type(right) or (type(left) in (int, float) and type(right) in (int, float))


def _compare(actual: Any, op: str, expected: Any) -> bool:
    if op == "is_missing":
        return actual is None
    if actual is None:
        return False
    if op in {"eq", "neq"}:
        return _same_type(actual, expected) and (actual == expected if op == "eq" else actual != expected)
    if op in {"gt", "gte", "lt", "lte"}:
        if not (isinstance(actual, int) and not isinstance(actual, bool) and isinstance(expected, int) and not isinstance(expected, bool)):
            return False
        return {"gt": actual > expected, "gte": actual >= expected, "lt": actual < expected, "lte": actual <= expected}[op]
    if op in {"in", "not_in"}:
        if not isinstance(expected, list):
            return False
        found = any(_same_type(actual, value) and actual == value for value in expected)
        return found if op == "in" else not found
    if op == "contains_any":
        if not isinstance(actual, str) or not isinstance(expected, list) or not all(isinstance(x, str) for x in expected):
            return False
        text = unicodedata.normalize("NFC", actual).lower()
        return any(unicodedata.normalize("NFC", x).lower() in text for x in expected)
    return False


_WINDOW_MEANINGS = {
    "f.failed_logins_{N}m": (("LOGIN",), "customer.id", "count", "failed"),
    "f.out_count_{N}m": (OUT, "account_id", "count", None),
    "f.bills_{N}m": (("BILL_PAY",), "account_id", "count", None),
    "f.card_count_{N}m": (("CARD_TXN",), "card_id", "count", None),
    "f.tr_max_{N}m": (("TRANSFER",), "account_id", "max", None),
}


def _leaf_matches(text: str) -> list[tuple[int, int, dict[str, Any]]]:
    found = history_leaves(text)
    for pattern, fact, op, capture in _LEAVES:
        for match in re.finditer(pattern, text, re.I | re.S):
            if isinstance(capture, tuple):
                window, count = match.group(capture[0]), match.group(capture[1])
                types, key, aggregate, restriction = _WINDOW_MEANINGS[fact]
                fact_name = catalogue_key(types, key, int(window), aggregate, restriction=restriction)
                operator, value = op.rstrip("12"), int(count)
            elif op == "is_missing":
                fact_name, operator, value = fact, "is_missing", None
            elif capture is None:
                fact_name, operator, value = fact, "eq", True
                if op == "eqfalse":
                    value = False
            elif op in {"gte", "gt", "lte", "lt", "eq", "neq"}:
                fact_name, operator, value = fact, op, int(match.group(capture))
            elif op == "eqnumber":
                fact_name, operator, value = fact, "eq", int(match.group(capture))
            elif op == "eqtrue":
                fact_name, operator, value = fact, "eq", True
            elif op == "eqfalse":
                fact_name, operator, value = fact, "eq", False
            elif op in {"in", "not_in"}:
                fact_name, operator = fact, op
                value = re.findall(r"NPSB|BEFTN|RTGS|INTERNAL", match.group(capture), re.I)
                value = [item.upper() for item in value]
            elif op == "in_numbers":
                fact_name, operator = fact, "in"
                value = [int(item) for item in re.findall(r"[+-]?\d+", match.group(capture))]
            elif op in {"in_strings", "not_in_strings"}:
                fact_name, operator = fact, op.removesuffix("_strings")
                value = [json.loads(item) for item in re.findall(_QUOTED, match.group(capture))]
            elif op == "contains_any_list":
                fact_name, operator = fact, "contains_any"
                value = re.findall(r"[\"'](.*?)[\"']", match.group(capture))
            elif op == "eqval":
                fact_name, operator, value = fact, "eq", "TRANSFER"
            elif op == "eqevent":
                fact_name, operator, value = fact, "eq", _EVENT_TYPES[match.group(capture).lower().replace("-", " ")]
            elif op == "eqstr":
                fact_name, operator, value = fact, "eq", match.group(capture).strip("\"'")
            elif op == "segment":
                fact_name, operator = fact, "eq"
                value = match.group(capture).upper().replace(" ", "_")
            elif op == "neqstr":
                fact_name, operator, value = fact, "neq", match.group(capture).strip("\"'")
            elif op == "contains_any":
                fact_name, operator, value = fact, "contains_any", [match.group(capture)]
            elif op == "eqsuccess":
                fact_name, operator, value = fact, "eq", match.group(capture).lower() == "successful"
            else:
                continue
            found.append((match.start(), match.end(), {"fact": fact_name, "op": operator, "value": value}))
    # Prefer the longest alias at each position and discard overlapping aliases.
    found.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    result, end = [], -1
    for item in found:
        if item[0] >= end:
            result.append(item)
            end = item[1]
    return result


def _condition(text: str, literals: dict[str, str]) -> tuple[dict[str, Any], set[str]]:
    leaves = _leaf_matches(text)
    for empty, node in [(r"all of an empty list of conditions are met, which is always true", {"all": []}),
                        (r"one of an empty list of values, which is never true", {"any": []})]:
        for m in re.finditer(empty, text, re.I):
            if not any(start <= m.start() < end for start, end, _ in leaves):
                leaves.append((m.start(), m.end(), node))
    leaves.sort(key=lambda item: item[0])
    if not leaves:
        raise CompilationFailed("rule condition has no supported facts")
    # Parse the desk's explicit parentheses and verbal groups with normal
    # AND-before-OR precedence. Words between known fact phrases are prose.
    pieces, cursor = [], leaves[0][0]
    for index, (start, end, node) in enumerate(leaves):
        gap = text[cursor:start] if index else text[:start]
        pieces.append(gap)
        pieces.append(f" LEAF{index} ")
        cursor = end
    pieces.append(text[cursor:])
    prose = re.sub(r"\bon top of both of those\b", "", " ".join(pieces), flags=re.I)
    tokens = re.findall(r"\(|\)|\b(?:and|or|not|either|both)\b|LEAF\d+", prose, re.I)
    tokens = [token.upper() if token.upper().startswith("LEAF") else token.lower() for token in tokens]
    nodes = {f"LEAF{i}": item[2] for i, item in enumerate(leaves)}
    for node in nodes.values():
        value = node.get("value")
        if isinstance(value, list):
            node["value"] = [literals.get(item, item) for item in value]
        elif isinstance(value, str):
            node["value"] = literals.get(value, value)
    position = 0

    def parse_atom(depth: int = 0) -> dict[str, Any]:
        nonlocal position
        if depth > 5:
            raise CompilationFailed("condition nesting exceeds five levels")
        if position >= len(tokens):
            raise CompilationFailed("incomplete condition")
        token = tokens[position]
        if token in ("either", "both"):
            position += 1
            left = parse_atom(depth + 1)
            connector = "or" if token == "either" else "and"
            if position >= len(tokens) or tokens[position] != connector:
                raise CompilationFailed("incomplete spoken group")
            position += 1
            return {"any" if token == "either" else "all": [left, parse_atom(depth + 1)]}
        if token == "not":
            position += 1
            return {"not": parse_atom(depth + 1)}
        if token == "(":
            position += 1
            result = parse_or(depth + 1)
            if position >= len(tokens) or tokens[position] != ")":
                raise CompilationFailed("unbalanced condition parentheses")
            position += 1
            return result
        if token.startswith("LEAF"):
            position += 1
            return nodes[token]
        raise CompilationFailed("invalid condition grouping")

    def parse_and(depth: int = 0) -> dict[str, Any]:
        nonlocal position
        items = [parse_atom(depth)]
        while position < len(tokens) and tokens[position] == "and":
            position += 1
            items.append(parse_atom(depth))
        return items[0] if len(items) == 1 else {"all": items}

    def parse_or(depth: int = 0) -> dict[str, Any]:
        nonlocal position
        items = [parse_and(depth)]
        while position < len(tokens) and tokens[position] == "or":
            position += 1
            items.append(parse_and(depth))
        return items[0] if len(items) == 1 else {"any": items}

    # No explicit connector between leaves means spoken conjunction.
    for i in range(len(tokens) - 2, -1, -1):
        if (tokens[i].startswith("LEAF") or tokens[i] == ")") and (
            tokens[i+1].startswith("LEAF") or tokens[i+1] in ("(", "not", "both", "either")
        ):
            tokens.insert(i + 1, "and")
    tree = parse_or()
    if position != len(tokens):
        raise CompilationFailed("invalid condition grouping")
    read_set = {leaf["fact"] for leaf in nodes.values() if leaf.get("fact") and not leaf["fact"].startswith("event.")}
    return tree, read_set


def _condition_text(text: str) -> str:
    decision = re.search(r"\b(?:approve|hold|decline)\b", text, re.I)
    lead = re.search(r"\b(?:if|when)\b", text, re.I)
    if lead is None:
        raise CompilationFailed("rule has no condition")
    start = lead.end()
    ends = [start + match.start() for pattern in (r"\bthen\b", r"\bonce that matches\b", r"\bwhen that matches\b")
            if (match := re.search(pattern, text[start:], re.I))]
    outcome = re.search(r"\b(?:approve|hold|decline)\b", text[start:], re.I)
    if outcome:
        ends.append(start + outcome.start())
    stop = min(ends, default=len(text))
    # Outcome-first desk wording places the verb before its 'when' clause.
    if decision and decision.start() < lead.start():
        stop = min((match.start() + start for pattern in (r"\bonce that matches\b", r"\bwhen that matches\b")
                    if (match := re.search(pattern, text[start:], re.I))), default=len(text))
    return text[start:stop]


def _normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFC", text).translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")).translate(str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789"))
    text = text.replace("যদি", "If")
    text = text.replace("এবং", "and").replace("অথবা", "or")
    text = re.sub(r"পরিমাণ\s+([+-]?\d+)\s+টাকা\s+(?:বা তার বেশি|অথবা বেশি)", r"amount is at least \1 Taka", text)
    text = re.sub(r"(?:গত )?(\d+) মিনিটে (\d+) বা তার বেশি বার ব্যর্থ লগইন", r"failed logins in the \1 minutes before this event are \2 or more", text)
    text = re.sub(r"(?:সিম|সিম কার্ড) (\d+) মিনিট আগে বা কম সময়ে বদলেছে", r"SIM was swapped \1 minutes ago or less", text)
    text = re.sub(r"নতুন (?:বেনিফিশিয়ারি|প্রাপক)", "new beneficiary", text)
    return text


class RuleEngine:
    def compile(self, ruleset: dict[str, Any]) -> RuleProgram:
        try:
            rules = []
            read_set: set[str] = set()
            for raw in ruleset["rules"]:
                if not raw["enabled"]:
                    continue
                literals = {}

                def protect(match):
                    token = f"__literal_{len(literals)}__"
                    quoted = match.group()
                    literals[token] = json.loads(quoted) if quoted.startswith('"') else quoted[1:-1]
                    return f'"{token}"'

                text = _normalize_text(_LITERAL.sub(protect, raw["text"]))
                condition, reads = _condition(_condition_text(text), literals)
                read_set.update(reads)
                decision_match = re.search(r"\b(approve|hold|decline)\b", text, re.I)
                if not decision_match:
                    raise CompilationFailed("missing decision")
                decision = decision_match.group(1).upper()
                reason = "NONE"
                for phrase, code in _REASONS.items():
                    if re.search(r"\b(?:as|for|because of)\s+(?:an?\s+)?" + re.escape(phrase) + r"\b", text, re.I):
                        reason = code
                        break
                if reason == "NONE" and re.search(r"\bno fraud reason\b", text, re.I):
                    reason = "NONE"
                stop = bool(re.search(r"(?:don't|don’t|do not) check any further rules|stop checking|stop evaluating", text, re.I))
                freeze = decision == "DECLINE" and bool(re.search(r"\bfreeze the account\b|\bfreeze (?:their|this) account\b", text, re.I))
                rules.append({
                    "id": raw["id"], "priority": raw["priority"], "when": condition,
                    "decision": decision, "reason": reason, "freeze": freeze, "stop": stop,
                })
            rules.sort(key=lambda rule: (rule["priority"], rule["id"]))
            default = ruleset["default"]
            return RuleProgram(
                {"rules": tuple(rules), "default": {"decision": default["decision"], "reason": default["reason"]}},
                frozenset(read_set),
            )
        except CompilationFailed:
            raise
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            raise CompilationFailed("could not compile ruleset") from error

    def evaluate(self, program: RuleProgram, event: Event, read_fact: ReadFact) -> RuleResult:
        matched, reasons = [], []
        default = program.executable["default"]
        decision = None
        severity = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}
        freeze = False

        def matches(condition: dict[str, Any]) -> bool:
            if "all" in condition:
                return all(matches(child) for child in condition["all"])
            if "any" in condition:
                return any(matches(child) for child in condition["any"])
            if "not" in condition:
                return not matches(condition["not"])
            fact = condition["fact"]
            if fact is None:
                return _compare(None, condition["op"], condition["value"])
            actual = _get_path(event, fact[6:]) if fact.startswith("event.") else read_fact(fact)
            return _compare(actual, condition["op"], condition["value"])

        for rule in program.executable["rules"]:
            if matches(rule["when"]):
                matched.append(rule["id"])
                candidate = rule["decision"]
                if decision is None or severity[candidate] > severity[decision]:
                    decision = rule["decision"]
                    reasons = [rule["reason"]]
                elif candidate == decision:
                    reasons.append(rule["reason"])
                freeze = freeze or rule["freeze"]
                if rule["stop"]:
                    break
        return RuleResult(
            decision or default["decision"],
            tuple(reasons or [default["reason"]]),
            tuple(matched),
            freeze and decision == "DECLINE",
        )
