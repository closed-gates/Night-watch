"""Link the desk's descriptions of prior events to the published history features."""
import re

from member_c_facts import FEATURES, OUT


# The predicate functions in the banking catalogue implement these desk filters.
_FILTER = {
    "dev_big_60m": "large", "small_card_10m": "small", "out_new_sum_90m": "new",
    "dev_fail_30m": "failed", "failed_25m": "failed", "mins_since_fail": "failed",
    "mins_since_login": "successful",
    **{f"failed_logins_{m}m": "failed" for m in (20, 30, 45, 60)},
}
_CATALOGUE = {
    (frozenset(spec.types), spec.key, spec.minutes, spec.aggregate, spec.field,
     _FILTER.get(name), spec.include_current): "f." + name
    for name, spec in FEATURES.items()
}
_EVENT_WORDS = {
    "LOGIN": r"log[ -]?ins?|logg(?:ed|ing) in|log in",
    "TRANSFER": r"transfers?|transferred|transferring",
    "MFS_CASHOUT": r"(?:mfs |mobile financial services? )?cash[ -]?outs?",
    "CARD_TXN": r"card (?:payments?|purchases?|transactions?|charges?)|payments? on (?:the )?(?:same|this) card",
    "BILL_PAY": r"bill (?:payments?|pays?)|bills? paid",
    "PASSWORD_RESET": r"password resets?|reset (?:the |their |a )?password",
    "SIM_SWAP": r"sim swaps?|sim (?:was )?swapped",
    "DEVICE_CHANGE": r"device changes?|changed (?:their |the )?devices?|switched devices?",
}
_KEYS = {"customer": "customer.id", "account": "account_id", "card": "card_id",
         "device": "device_id", "payee": "counterparty.account_id",
         "recipient": "counterparty.account_id", "beneficiary": "counterparty.account_id"}
_WINDOW = re.compile(r"\b(\d+)[ -]+min(?:ute)?s?\b")
_INCLUDE = re.compile(r"\b(?:includ(?:e|es|ed|ing)|count(?:s|ed|ing)?) (?:also )?(?:the )?(?:current|this) "
                      r"(?:one|event|payment|transaction|transfer|cash[ -]?out)|"
                      r"\b(?:current|this) (?:one|event|payment|transaction|transfer|cash[ -]?out) (?:also )?(?:counts|is included)")
_EXCLUDE = re.compile(r"\b(?:exclud\w*|not (?:including|counting)|without (?:counting|including)) (?:the )?(?:current|this) \w+|"
                      r"\b(?:current|this) \w+ (?:does not count|is (?:not included|excluded))")
_SUBJECT = re.compile(r"\b(?:the |this )?(?:number|how many|count|total|combined|sum|maximum|largest|highest|"
                      r"distinct|unique|different|minutes?|whole minutes|time (?:elapsed|since)|"
                      r"memo|method|device id|new device|last|latest|most recent|earlier|prior|failed logins?|"
                      r"outgoing payments?|card payments?|bill payments?|transfers?|cash[ -]?outs?)\b", re.I)
_VALUE = r'"__literal_\d+__"|[+-]?\d+|true|false|null'
_COMPARISON = re.compile(
    r"\b(?:(?:is|are|was|were) (?:missing or null|missing)|"
    r"contains any of (?:these,?\s*ignoring case:\s*)?(?P<words>\"__literal_\d+__\"(?:\s*(?:,\s*(?:(?:or|and) )?|or |and )\"__literal_\d+__\")*)|"
    r"(?:is|are|was|were|equals?|equal(?:s)? to)\s+"
    r"(?:(?P<op>at least|at most|more than|less than|no more than|no less than|not equal to|something other than|equal to|exactly) )?"
    rf"(?:(?:the )?(?:number|string|boolean) )?(?P<value>{_VALUE})(?: taka)?(?P<suffix> or more| or less)?)", re.I)
_OPS = {"at least": "gte", "no less than": "gte", "or more": "gte", "at most": "lte",
        "no more than": "lte", "or less": "lte", "more than": "gt", "less than": "lt",
        "not equal to": "neq", "something other than": "neq"}
_COUNT_FIRST = re.compile(
    r"\b(?:(?P<op>at least|at most|more than|less than|exactly) )?(?P<n>\d+)"
    r"(?P<suffix> or more| or less)? (?=(?:(?:distinct|different|unique|earlier|prior|failed|successful|unsuccessful) )*"
    r"(?:agents?|senders?|customers?|accounts?|devices?|logins?|outgoing payments?|transfers?|mfs cash|card payments?|bill payments?))", re.I)
_NEXT_CLAUSE = re.compile(r"\b(?:and|or)\s+(?!(?:mfs cash|cash[ -]?outs?|card payments?|bill payments?|"
                          r"transfers?|transferred|logins?|including|excluding)\b)|[;()]", re.I)


def catalogue_key(types, key, minutes, aggregate="count", field="amount", restriction=None, current=False):
    return _CATALOGUE.get((frozenset(types), key, minutes, aggregate, field, restriction, current))


def _meaning(phrase):
    """Return the catalogue signature, or nothing for an ordinary event-field predicate."""
    s = phrase.lower().replace("’", "'")
    window = _WINDOW.search(s)
    elapsed = re.search(r"\bminutes?\b.*?\b(?:since|from|ago|elapsed)\b|\btime (?:elapsed|since)\b", s)
    recent = re.search(r"\b(?:last|latest|most recent|previous)\b", s)
    if not (window or elapsed or recent):
        return
    # Qualifiers describe whether to include this payment, not another event type.
    current = bool(_INCLUDE.search(_EXCLUDE.sub("", s)))
    s = _INCLUDE.sub("", _EXCLUDE.sub("", s))
    types = {kind for kind, pattern in _EVENT_WORDS.items() if re.search(r"\b(?:" + pattern + r")\b", s)}
    if re.search(r"\b(?:outgoing|outbound|money[ -]out) (?:payments?|transactions?)\b", s):
        types.update(OUT)
    if not types:
        return
    if re.search(r"\b(?:unsuccessful|failed|failures?|unsuccessfully)\b|success (?:is|equals) false", s):
        restriction = "failed"
    elif re.search(r"\b(?:successful|successfully)\b|success (?:is|equals) true", s):
        restriction = "successful"
    elif re.search(r"(?:at least|no less than) 10000\b|10000(?: taka)? or more", s):
        restriction = "large"
    elif re.search(r"(?:at most|no more than) 100\b|100(?: taka)? or less", s):
        restriction = "small"
    elif re.search(r"\bamount (?:is |was |of )?(?:at (?:least|most)|(?:more|less) than|[+-]?\d)", s):
        restriction = "unpublished amount filter"
    elif re.search(r"new (?:payees?|beneficiar|recipients?)|never paid|first[ -]seen.*(?:null|missing)", s):
        restriction = "new"
    else:
        restriction = None
    scope = re.search(r"\b(?:same|this|current) (payee|recipient|beneficiary|account|customer|device|card)\b", s)
    key = _KEYS[scope[1]] if scope else None
    field = "amount"
    if window:
        minutes = int(window[1])
        if re.search(r"\b(?:distinct|unique|different|senders|payers)\b", s):
            aggregate = "distinct"
            if re.search(r"\bagents?\b", s):
                field = "agent_id"
            elif re.search(r"(?:distinct|unique|different) (?:values of (?:the )?)?(?:customers?|people|persons?|users?)", s):
                field = "customer.id"
            elif re.search(r"(?:distinct|unique|different) (?:values of (?:the )?)?devices?", s):
                field = "device_id"
            else:
                field = "account_id"
        elif re.search(r"\b(?:largest|maximum|highest|biggest)\b", s):
            aggregate = "max"
        elif re.search(r"\b(?:sum|summed|combined|total (?:amount|value|taka)|total of (?:the )?amounts?)\b", s):
            aggregate = "sum"
        else:
            aggregate = "count"
    elif elapsed:
        minutes, aggregate = None, "elapsed"
    else:
        minutes, aggregate = None, "latest"
        if "memo" in s:
            field = "memo"
        elif "method" in s:
            field = "method"
        elif "device" in s and "DEVICE_CHANGE" in types:
            field = "new_device_id"
        else:
            return
    # Short desk wording can omit the key only if the rest identifies one row.
    if key is None:
        keys = {k[1] for k in _CATALOGUE if k[0] == types and k[2:] == (minutes, aggregate, field, restriction, current)}
        if len(keys) == 1:
            key = keys.pop()
    return types, key, minutes, aggregate, field, restriction, current


def history_leaves(text):
    found = []
    for quantity in _COUNT_FIRST.finditer(text):
        end, depth = len(text), 0
        for boundary in _NEXT_CLAUSE.finditer(text, quantity.end()):
            word = boundary.group()
            if word == "(":
                depth += 1
            elif word == ")" and depth:
                depth -= 1
            elif not depth:
                end = boundary.start()
                break
        owner = re.search(r"\b(?:this|the same) (?:account|customer|device|card|payee) "
                          r"(?:has |had )?(?:already )?(?:made |seen |had |sent )?$", text[:quantity.start()], re.I)
        start = owner.start() if owner else quantity.start()
        meaning = _meaning(text[start:end])
        if meaning and meaning[2] is not None:
            op = _OPS.get((quantity["suffix"] or quantity["op"] or "").strip().lower(), "eq")
            found.append((start, end, {"fact": catalogue_key(*meaning), "op": op, "value": int(quantity["n"])}))
    comparisons = list(_COMPARISON.finditer(text))
    for start in _SUBJECT.finditer(text):
        for match in comparisons:
            if match.start() <= start.start():
                continue
            phrase = text[start.start():match.start()]
            # A feature can contain an event list, but cannot span two predicates.
            if re.search(r"\b(?:and|or)\s+(?:it is |either |both |(?:the )?(?:number of|amount is|memo is|count of))", phrase, re.I):
                break
            meaning = _meaning(phrase)
            if meaning:
                fact = catalogue_key(*meaning)
                if match["words"]:
                    op, value = "contains_any", re.findall(r'__literal_\d+__', match["words"])
                elif match["value"] is None:
                    op, value = "is_missing", None
                else:
                    op = _OPS.get((match["suffix"] or match["op"] or "").strip().lower(), "eq")
                    v = match["value"]
                    if v.startswith('"'):
                        value = v[1:-1]
                    elif v.lower() in ("true", "false", "null"):
                        value = {"true": True, "false": False, "null": None}[v.lower()]
                    else:
                        value = int(v)
                found.append((start.start(), match.end(), {"fact": fact, "op": op, "value": value}))
                break
            # Permit a threshold inside "whose amount is at least 10000" filters.
            if not re.search(r"\b(?:whose|with (?:an? )?) (?:transaction )?amount\s*$", phrase, re.I):
                break
    return found
