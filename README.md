# Night-watch

Python 3.10+ starter for the RUET Night Watch service. All modules use the standard library.

## Run from the repository root

```sh
python server.py
python -m unittest -v
```

Run the tests in a separate terminal if the server is running. The service listens on port 8000 or the value of the PORT environment variable. GET /health works immediately. POST /decide rejects malformed JSON and delegates JSON objects to delivery. Unimplemented handlers return HTTP 501 so a stub cannot accidentally approve a payment.

## Parallel work

- **A — member_a_delivery.py and server.py.** Validate the full event and account references, own one queue and Night instance per session, and cache the original payload, status and body by sequence. Call process_ordered once in sequence. Let other requests enter while waiting for a gap. Start with a fake OrderedBank to test sequencing independently.
- **B — member_b_rules.py.** Implement compile and evaluate. Keep the expression tree inside RuleProgram.executable. Return the complete enabled built-in and feature read set even for short-circuited rules. Read current event fields directly and use the supplied callback for computed facts. Test with an in-memory fact dictionary and the two practice rulesets.
- **C — member_c_banking.py.** Extend Night or add banking state types, implement all 15 event paths, and resolve facts against pre-event history. Own initialization, compilation fallback, holds, capacity, freezes, verdicts and response serialization. Start with a fake Rules implementation that forces each decision. On start, populate Night.balances with all configured accounts before returning so A can validate later references.

## Shared contract

shared.py defines the envelope, allowed event types, HTTP reply, rule program and result, per-night state, and three callable interfaces. Event describes the common keys. Pass the complete validated JSON object through so event-specific blocks survive. Agree on signature changes together. C owns additions to Night.

1. HTTP passes a JSON object to Delivery.submit. A validates it and dispatches to OrderedBank.process_ordered(night, event). A serializes changes per night and publishes the reply before processing the next sequence.
2. C calls Rules.compile on start or update. CompilationFailed is a domain error for C to handle as 422. NotImplementedError only marks unfinished skeleton code.
3. When a debit reaches the rule engine, C calls Rules.evaluate with a callback returning a pre-event fact value or None. B returns ordered reasons, IDs and the freeze request. C applies final overrides and money effects and returns Reply. A replays this exact reply for identical duplicates.

## First integration check

Replay the supplied Night_Watch_Night_0.json. In the original workspace this is in ../problem_set. Send sequence 4 before 3 using overlapping requests. Compare every delivery to the fixture. At sequence 6 expect HOLD, ACCOUNT_TAKEOVER, R-ATO-03, no freeze, and 65000 available. The included smoke test covers HTTP wiring only.
