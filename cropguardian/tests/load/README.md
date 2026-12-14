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

TLS: `make certs` creates a local CA; trust it where k6 runs. The scripts never turn certificate
checks off. Plain HTTP does not work: session cookies are always `Secure` (by design), so a client
never sends them back over `http://`.

What the scripts do like a browser (so nothing is relaxed on the server):
- solve the proof-of-work captcha (`lib.js` `solveCaptcha`, same algorithm as `core/captcha.py`) and
  wait 2.5 s, because answers sent less than 2 s after the challenge are refused;
- send `Origin` (= `BASE_URL`, override with `ORIGIN`) and `X-CSRF-Token` on every write;
- send the session as an explicit `Cookie` header: k6 resets VU cookie jars between iterations,
  which produced random 401 bursts in the first run.

k6 copies `setup()` data (demo-session cookies) into `--summary-export` files;
`tests/load/scrub_summary.py` removes it and `make load` / `make chaos` run it after k6.

### Run used on 2026-12-14 (Windows laptop, no local k6)
An antivirus that intercepts HTTPS through the host (Avast Web Shield here) re-signs local TLS with
its own root, so k6 stayed inside the Docker network: the API image from `backend/Dockerfile` on the
`cropguardian-test_default` network with a throwaway CA and certificate for `host.docker.internal`,
and `grafana/k6` started with `--network cropguardian-test_default --add-host
host.docker.internal:<api container IP>` and the CA mounted as `/etc/ssl/cert.pem`. Numbers:
`docs/RUNBOOK.md` → *Capacity*.

Chaos drill: `make chaos` (`infra/chaos/chaos.sh`) kills one API replica of `make up-prod` during
`read_mix` and passes only if the error rate stays under 1 % and the replica comes back.
