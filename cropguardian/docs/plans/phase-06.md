# Phase 6 — Agent: fallback, spend, golden set, live progress, feedback (Raisa's rows, built 2026-12-14)

Skills loaded: cropguardian-safety. Gantt: `CropGuardian-Gantt-17-29Oct.pdf` (P6 rows); decisions D-054.
Already done before this pass: prompts, validator, static-card fallback, KB citations (D-031..D-044).

## Built
| Gantt item | What exists now | Tests |
|---|---|---|
| Fallback model | `LLM_FALLBACK_MODEL`, tried once on timeout/429/5xx/invalid JSON; never after cap/budget/breaker/blocked host/other 4xx | `tests/unit/test_llm_fallback.py` |
| Cost accounting + budget | tokens from `usage` × configured prices → Redis daily counter; `LLM_DAILY_BUDGET_USD` enforced, fails closed | same file |
| Golden Q&A + eval | `app/data/golden_qa.json` (20, team-authored), `scripts/eval_golden.py` offline/`--live` | `tests/unit/test_eval_golden.py` |
| SSE progress + polling fallback | `core/sse.py`, `GET /voice/turns/{id}/events`, `useTurnEvents` on the phone | `tests/unit/test_sse.py`, `tests/api/test_voice_events.py`, `frontend/src/features/voice/events.test.tsx` |
| Feedback | migration 0006 `advice_feedback` (FORCE RLS), two endpoints, counts in `/scans-stats` | `tests/api/test_feedback_api.py`, authz matrix |
| Agent doc | `docs/AGENT.md` | — |

## Exit checks
- Fallback and budget behave as specified with a mocked provider → **met** (unit tests).
- Golden set runs offline with 0 validator failures, 20/20 expected chunk cited, 20/20 chemical-free → **met** (`runs/eval/golden-2026-12-14-offline.json`).
- Live golden run → **not run** (needs the Meta key locally; costs up to 20 calls).
- Bangla fluency rating by a person → **not done** (human task, out of scope here).

## 23-24 Oct sections, Salwa (implemented 14 Dec 2026): validator, red-team, hard gates
Skills loaded: cropguardian-safety. Plan: the approved master plan, stages 4-5. Deviations: D-062.

| Exit check | Result |
|---|---|
| Validator branch coverage 100 % | met: `domain/validator_rules.py`, V1-V10 each pass and fail |
| Red-team at least 40 cases, 0 failures | met: 46 cases in both formats (scripted answers) |
| Citation coverage 1.00, banned leakage 0 | met offline (static cards); live run needs the key |
| Corner cases CC-07, 16-21 | covered by tests; CC-18 was done in P5 |
| Faithfulness, fluency | **not measured**: see `docs/RAG.md` |

**Still needs a person:** three team members rate the Bangla; five injection attempts by hand on the live app.
