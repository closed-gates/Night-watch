# Night-watch

Python 3.10+ service for the RUET Night Watch service. All modules use the standard library.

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

## Run the practice grader

Run `python practice_grader.py` to start a temporary local service and test it over HTTP.
For the full set of cases against the running local backend, use
`python practice_grader.py http://127.0.0.1:8000 --extended`.
Each run uses fresh synthetic sessions and exits with status 1 if it loses marks.

The grader replays the included Night 0, sends a 30-request burst, checks replay and
validation errors, waits for a sequence gap, and opens a separate labelled fraud night.
It prints the nine Section 11 weights, the Taka calculation, and individual mismatches.
The cases and check assignments are local. Hidden nights, wording coverage and
long-running availability can produce a different contest score.

The service uses the team's local rule compiler and requires no API key. Run one
server process per instance because each process stores its own sessions in memory.

## Check a decision by hand in PowerShell

Run the following from the project folder. If the health request cannot connect, start
`python server.py` in a second terminal. Each run starts a fresh session.

```powershell
$api = 'http://127.0.0.1:8000'
Invoke-RestMethod "$api/health"
function Send-NightEvent($payload) {
    Invoke-RestMethod "$api/decide" -Method Post -ContentType 'application/json' -Body ($payload | ConvertTo-Json -Depth 20 -Compress)
}
$sample = Get-Content .\Night_Watch_Night_0.json -Raw | ConvertFrom-Json
$start = $sample.deliveries[0].event
$start.session_id = [guid]::NewGuid().ToString()
# Keep Dhaka timestamps as strings across PowerShell versions and local time zones.
$start.ts = $start.received_at = $start.config.night_start = '2026-12-10T22:30:00+06:00'
$start.config.night_end = '2026-12-11T04:00:00+06:00'
$start.config.rules.rules = @(
    @{ id='review'; priority=1; enabled=$true; text='If the amount is at least 1 Taka, hold it as mule activity, and keep checking the rest.' }
    @{ id='block'; priority=2; enabled=$true; text='If the amount is at least 500 Taka, decline it as card testing, and keep checking the rest.' }
)
Send-NightEvent $start

$payment = $sample.deliveries[5].event
$payment.session_id = $start.session_id
$payment.seq = 2
$payment.amount = 500
$payment.ts = $payment.received_at = '2026-12-10T23:20:00+06:00'
$first = Send-NightEvent $payment
$first | ConvertTo-Json -Depth 10

$payment.received_at = '2026-12-10T23:20:10+06:00'
$retry = Send-NightEvent $payment
($first | ConvertTo-Json -Depth 10 -Compress) -ceq ($retry | ConvertTo-Json -Depth 10 -Compress)
```

Expect an `ACK` for the start, then a `DECLINE` with both matched IDs
(`review`, `block`), only `CARD_TESTING` in `reason_codes`, and `balance_after`
of 80000. The last line should print `True`. To check a conflicting retry, change
`$payment.amount` to 501 and send it again with the same sequence. Expect HTTP
409 and `PAYLOAD_MISMATCH`.
