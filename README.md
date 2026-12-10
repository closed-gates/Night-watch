# Night Watch

Night Watch is a Python API for reviewing financial events against configurable fraud rules. It returns a decision for each event and tracks per-session account balances, prior activity, holds, and freezes.

## How it works

The API validates each event and its session sequence, then processes events in order. Repeated requests with the same sequence and payload receive the original response; conflicting or stale sequences are rejected.

Rules are written in a supported English format and compiled into conditions. During evaluation, the rule engine combines event fields with facts calculated from earlier session history, such as recent card payments. Banking logic applies the resulting decision to balances and holds, records relevant history, and returns a JSON response.

The service uses Python 3.10+ and the standard library. `server.py` provides a local HTTP server. `api/index.py` exposes the API as a Vercel Python Function.

## API

- `GET /` returns the service name, status, and available endpoints.
- `GET /health` returns `{"status":"ok"}`.
- `POST /decide` accepts one JSON event. Every event includes `session_id`, positive `seq`, `type`, `ts`, and `received_at`; additional fields depend on the event type. Timestamps use the `+06:00` offset.

Session and rule-management events return an `ACK`. Financial events return a decision (`APPROVE`, `HOLD`, or `DECLINE`), reason codes, matched rule IDs, actions, the resulting balance, relevant facts, and an explanation. Invalid requests return a 4xx response; rule compilation failures return 422.

Session data is held in process memory. A local deployment keeps it in the running server process. Vercel Functions may run requests in separate or newly created instances, so persistent multi-request session behavior requires an external store.
