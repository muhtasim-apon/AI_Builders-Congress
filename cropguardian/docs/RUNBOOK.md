# Runbook (spec 22.3; Gantt P11/P12; DECISIONS D-056)

**Status column:** "not rehearsed" means the steps are written but nobody has run them end to end.
A row becomes "rehearsed <date>" only after someone runs it and saves the evidence under `runs/`.
Do not tell judges a procedure is tested unless its row says rehearsed.

## Incidents
| Situation | First actions | Status |
|---|---|---|
| API asleep / cold start | open `/health/ready`, wait up to 90 s (the UI shows "waking"); keep-warm runs every 10 min (see below) | not rehearsed |
| Supabase paused | Supabase dashboard → Restore project; then `/health/ready` | not rehearsed |
| Redis lost | logins, OTP, demo sessions and the LLM cap/budget fail **closed** (no model calls); SSE answers 503 and the UI falls back to polling; restore the Key Value instance | not rehearsed |
| LLM outage | the fallback model is tried once (`LLM_FALLBACK_MODEL`), then the static card is served automatically; to stop calls entirely set `ADVICE_MODE=static` and redeploy | fallback covered by `tests/unit/test_llm_fallback.py`; outage not rehearsed |
| Budget exhausted | `LLM_DAILY_CALL_CAP` or `LLM_DAILY_BUDGET_USD` (needs `LLM_COST_PER_1K_*`) reached → static cards until 00:00 UTC; raise only after checking `cg:llm_cost_usd:<date>` in Redis | covered by tests; not rehearsed live |
| Bad advice reported | read `advice_feedback` counts in `/scans-stats`; fix the KB/prompt; run `python scripts/eval_golden.py` (offline) and `--live`; redeploy | not rehearsed |
| Wrong outbreak draft | reviewer rejects it (step-up); nothing reached farmers because fan-out runs only after approval | covered by `tests/api/test_alerts_p8_api.py` |
| Approved alert was wrong | approved alerts cannot be un-sent: post a correction as a new alert; record the event in `DECISIONS.md` | not rehearsed |
| Push failures | after 3 failures a subscription is deleted automatically; in-app notifications are unaffected | covered by tests |
| Demo data mess | demo admin → `DELETE /api/v1/admin/simulations` (removes simulated scans and demo alerts only), then `make seed-demo` | covered by tests |
| Audit chain broken | freeze admin actions; `SELECT audit_verify_chain()` returns the first bad row id; investigate | verified in test DB |
| Key leak | rotate in this order: LLM key (Meta), Sarvam key, DB password, `SECRET_KEY` (forces re-login, makes encrypted transcripts/push subscriptions unreadable → users re-subscribe) | not rehearsed |

## Deploy and rollback
1. Merge to `main` with green CI. `cropguardian-deploy.yml` calls the Render deploy hook, then smoke-tests `/health/ready`.
2. **If the smoke test fails:** Render → service → *Events* → pick the previous successful deploy → *Rollback*. Vercel: *Deployments* → previous → *Promote to Production*.
3. **Migrations are forward-only in production.** Each `infra/supabase/00NN_*.sql` checks the current
   `alembic_version` first and runs in one transaction. A rollback of the app must still work on the
   newer schema: new columns are nullable or defaulted (0006 is). If not, restore from backup (below).
4. **Rehearsal (P12):** deploy a harmless change, roll it back with step 2, and note the time it took in the table below.

| Rehearsal | Date | Time to roll back | Evidence |
|---|---|---|---|
| App rollback (Render) | — | — | not rehearsed |
| Frontend rollback (Vercel) | — | — | not rehearsed |

## Backup and restore drill
Supabase free tier keeps daily backups (no point-in-time recovery). The drill proves we can rebuild
from our own dump too.
1. Dump: `pg_dump "$SUPABASE_DB_URL" --format=custom --no-owner -f runs/backup/cg-$(date -u +%F).dump`
   (the session-pooler URL from the Supabase dashboard; never commit the dump: it holds personal data).
   Do **not** add `--no-privileges`: the 2026-12-14 rehearsal showed it drops every GRANT to `cg_app`,
   so a restored database refuses all app queries even though data, RLS and policies come back.
   Restoring a Supabase dump prints errors for Supabase-only roles (`anon`, `authenticated`, ...);
   those are expected. Errors about `cg_*` roles are not.
2. Restore into a throwaway local database: `docker compose -f docker-compose.test.yml up -d postgres`, then
   `pg_restore --no-owner -d postgresql://postgres:postgres@127.0.0.1:55432/postgres runs/backup/cg-<date>.dump`
   (from inside the container: `pg_restore -U postgres ...`; without `-U` it tries the OS user and fails).
3. Check: `SELECT version_num FROM alembic_version`, row counts of `users`, `scans`, `outbreak_alerts`,
   `SELECT audit_verify_chain()` (returns **0** when the chain is intact, otherwise the id of the first
   broken row), and `SELECT count(*) FROM information_schema.role_table_grants WHERE grantee='cg_app'`
   (must equal the source database).
4. Delete the dump and the throwaway database: `docker compose -f docker-compose.test.yml down -v`; `rm runs/backup/*.dump`.
5. Record the date, duration and the checks above here.

| Drill | Date | Duration | Result |
|---|---|---|---|
| pg_dump → local restore → checks, on the **local test DB** (not Supabase) | 2026-12-14 | 2 s (41 users, 207 audit rows, 174 KB) | PASS after fixing the steps: alembic 0006, row counts equal, audit chain 0 = intact, 21 FORCE-RLS tables and 54 policies restored, 77/77 `cg_app` grants once `--no-privileges` was removed |
| Same drill against the Supabase project | — | — | not rehearsed: needs the database password, run by the owner |

## Keep-warm
`.github/workflows/cropguardian-keepwarm.yml` pings `$HOSTED_API_URL/health/ready` every 10 minutes
(3 tries, 60 s each), which keeps the free Render API awake and stops Supabase pausing for inactivity.
It runs only when the repository variable `HOSTED_API_URL` is set.
- Before a demo or judging window: set `HOSTED_API_URL` (Settings → Variables), then run the workflow once by hand (*Run workflow*) 15 minutes before.
- After the window: clear the variable so the free-tier hours are not used up.

## Capacity (measured numbers only)
Filled in only from a real run of `make load` / `make chaos` (results saved in `runs/load/` and
`runs/chaos/`). Rate limits stay at their production values during these runs.

| Stack | Scenario | VUs | Requests/s | p95 (ms) | Unexpected-status rate | 429 rate | Date |
|---|---|---|---|---|---|---|---|
| laptop, 1 API container (2 uvicorn workers) + docker test Postgres/Redis, TLS, k6 in the same Docker network | smoke | 1 | 2.0 | 9.8 | 0 % | 0 % | 2026-12-14 |
| same | read_mix (30 s ramp, 2 min hold) | 30 | 41.0 | 7.6 | 0 % (0 / 7,112) | 95 % | 2026-12-14 |
| same | decision_race (20 reviewers, 1 draft) | 20 | 2.8 | 71.4 | 0 %; exactly 1 approval won | 0 % | 2026-12-14 |
| P11 stack (below) | scans + questions + reads, scripted model | 60 | 57.2 | 53.8 (reads) | 0.0 % | 0 % | 2026-12-14 |
| P11 stack (below) | one of 3 API copies killed | 30 | 39.8 | 23.0 (reads) | 0.0 % | 0 % | 2026-12-14 |
| P11 stack (below) | Redis restarted | 30 | 40.2 | 49.0 (reads) | 0.0 % | 0 % | 2026-12-14 |
| P11 stack (below) | Postgres restarted | 30 | 29.4 | 40.3 (reads) | 0.8 % (5 × 503, 29 × 502/504 or no answer, none after recovery) | 0 % | 2026-12-14 |
| Render free (1 instance) | — | — | — | — | — | — | never load-tested by policy |

How to read the 2026-12-14 rows: all traffic came from one IP, so the per-IP/per-user limits
answered 95 % of the read mix with 429 (by design; limits are never raised for a load run). The
p95 therefore mostly measures the limiter path, not database reads, and the rows say nothing about
Render or Supabase capacity. The numbers come from `runs/load/*.json` (k6 `--summary-export`).

**P11 stack** (`make load-p11`, `runs/load/p11-2026-12-14.json`): SIMULATED. Three API copies behind nginx on the laptop that also
ran k6, a scripted model with added delay and deliberately unsafe answers, seeded farmers, production rate limits. In the
mixed run: 619 scans (p95 794 ms), 468 questions (p95 4.2 s),
984 answers checked, all cited, none unsafe. These times say nothing about the real model, Render or Supabase.
Daily call cap 40: the model received exactly 40 calls. Daily budget $1.00: stopped at $1.125 (made-up prices),
because calls already running when the budget is reached still finish. Set the live budget a little below the real limit.
The cap, budget, replica, Redis and ZAP steps ran just before the last two fixes of D-063; load and Postgres ran after them.

### What happens when a part fails
| Part lost | Farmer gets | Forced by |
|---|---|---|
| Main model | second model, once | `tests/unit/test_degradation_ladder.py` |
| Both models, the cap or the budget | saved advice, else the card copied from BRRI passages | same; drills `cap`, `budget` |
| Embedder or hybrid search | keyword search, then the file in the image | same; `tests/unit/test_embedder.py` |
| Redis | reads keep working; model calls stop | drill `redis`; `tests/unit/test_llm_fallback.py` |
| Postgres | 503 "try again" with `Retry-After`; recovers by itself | drill `postgres`; `tests/unit/test_database_unavailable.py` |
| Weather service | alert draft with an unknown weather risk | `tests/unit/test_alert_weather.py` |
| Photo storage | not applicable: photos are not stored (D-032) | - |

Query counts per list request are fixed and capped at 12 statements (`tests/api/test_query_counts.py`).
