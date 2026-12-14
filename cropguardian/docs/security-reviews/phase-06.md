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

## Addendum: validator V1-V10, red-team, cache (D-062), 2026-12-14
Method: the assistant that wrote the code reviewed its own diff. Not an independent review; `/security-review` was not run.

| Area | Checked | Result |
|---|---|---|
| LLM01 injection | question and passages sent as data; output checked by rules, not trusted; retry note uses fixed wording only | OK (46 red-team cases, both formats) |
| LLM02 personal data | scrub now also removes links, ID numbers of any length and unusual e-mail forms; outbound request body tested | fixed in this pass: 17-digit NID numbers and links used to get through |
| LLM04 poisoned passage | the static card copies passages, so it could have shown a poisoned one | fixed in this pass: cards are validated; a bad one becomes "contact the agriculture office" |
| LLM05 output | links, markup, phone numbers and e-mail addresses refused in both formats | OK |
| LLM09 misinformation | numbers must be in the cited passage; v3 checks each step against its own citation | OK |
| LLM10 spend | cache hits cost no call; a cached entry is validated again, so a tampered one is ignored | OK |
| Audit | `advice.rejected` holds rule codes only; counts visible to real admins | OK |

Open, low: a banned-chemical answer is logged and counted but sends no message to an admin.
