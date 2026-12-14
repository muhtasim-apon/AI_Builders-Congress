# Security review: phase 6 agent completion (D-054)

Date: 2026-12-14. Scope: `services/llm.py` (fallback, budget), `core/sse.py`, `api/v1/voice.py` (events,
feedback), `services/feedback.py`, `api/v1/scans.py` feedback hunk, migration 0006 (`advice_feedback`),
`scripts/eval_golden.py`, `frontend/src/features/voice/api.ts` (EventSource).
Method: **author's own review** while building (not yet the independent `/security-review` pass; run it
before `make gate PHASE=6` and replace this note with its result).

| Area | Checked | Result |
|---|---|---|
| Spend | fallback only on retry-worthy failures; cap + budget checked before every model; Redis down → no call | OK (unit tests) |
| Logging | model, tokens, cost, fallback flag only; no prompt/answer/transcript | OK |
| SSE | owner check before any stream (404); Origin allow-list (`null` refused); 3 streams/user; slot released in `finally`; 90 s cap | OK (13 + 5 tests) |
| Feedback | farmer-only, owner_only; fixed reason codes, no free text; only on advice actually given; FORCE RLS, staff read own tenant; SQL from constants, bound parameters | OK (API tests + matrix) |
| Golden set | team-authored label kept in file and output; offline mode never calls a model | OK |

Open findings: none recorded. No UNRESOLVED-HIGH.
