# Security review: phase 11 hardening (D-056)

Date: 2026-12-14. Scope: `tests/api/test_query_counts.py`, `tests/load/k6/*`, `infra/chaos/chaos.sh`,
`infra/zap/*`, Makefile targets, `docs/security/owasp-mapping.md`, `docs/RUNBOOK.md`, gate steps.
Method: **author's own review** (run the independent `/security-review` before `make gate PHASE=11`).

| Area | Checked | Result |
|---|---|---|
| Load scripts | refuse `*.onrender.com` / `*.vercel.app`; demo tenant sessions only; no credentials in files; rate limits not raised | OK |
| TLS | no script disables certificate checks; local CA must be trusted instead | OK |
| Chaos script | local compose stack only; refuses hosted URLs; kills/starts only the project's own api container | OK |
| ZAP | config mounted read-only; reports to `runs/zap/`; documented as not run | OK |
| Honesty | capacity table and ZAP/k6 rows say "not measured / not run"; gate never reports their results | OK |

Open findings: none. No UNRESOLVED-HIGH.

## Addendum, 14 Dec 2026: Salwa's part (D-063)
Author's own review, not independent.

| Area | Result |
|---|---|
| Retries skipped the daily call cap | FIXED: every attempt takes its own place under the cap |
| Database outage answered 500 | FIXED: 503 without internal details; our own SQL faults stay 500 |
| nginx accepted only 1 MB on photo and voice routes | FIXED: 8 MB on those two routes only; the API still applies its own limits |
| OWASP table said no images reach the model | FIXED: the leaf photo does (D-031) |
| Load stack | local only, throwaway database, scripted model, no real key; rate limits unchanged |
| ZAP baseline | 0 high, medium or low alerts; 3 informational |
| Accepted | the budget can be passed by calls already running |
