# Load tests (k6) — Gantt P11, DECISIONS D-056

Run against a **local or staging** stack only. The scripts refuse `*.onrender.com` and
`*.vercel.app` (free-tier hosts must not be load-tested).

```bash
make up-prod                                  # api x3 behind nginx, workers x2
make load                                     # smoke, then read_mix (30 VUs), then decision_race
BASE_URL=https://localhost make load
```

| Script | What it checks |
|---|---|
| `k6/smoke.js` | health endpoints answer, p95 < 500 ms |
| `k6/read_mix.js` | 30 VUs on 3 shared demo farmers reading scans/alerts/notifications/map/KB; unexpected-status rate < 1 %, p95 of successful reads < 800 ms; `rate_limited` reported |
| `k6/decision_race.js` | 20 requests from 5 demo reviewers approve one simulated draft at once: exactly one 200, the rest 409/429, no 5xx |

Rate limits are **not** raised for load runs (CLAUDE.md: never weaken a default for a test). From one
machine the demo-session limit (10 per hour per IP) allows `make load` about once an hour; a 429 is an
expected answer and is reported as `rate_limited`, a 5xx fails the run.

Scans are not load-tested here: each one calls the paid vision model. The thresholds are **targets**;
measured numbers go in `docs/RUNBOOK.md` → *Capacity* only after a real run (`runs/load/`).

TLS: `make certs` creates a local CA. Trust it in the OS store (or point `BASE_URL` at the plain-HTTP
API port of the dev stack). The scripts never turn certificate checks off.

Chaos drill: `make chaos` (`infra/chaos/chaos.sh`) kills one API replica of `make up-prod` during
`read_mix` and passes only if the error rate stays under 1 % and the replica comes back.
