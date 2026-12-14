# Security review: phase 8 alerts (D-055)

Date: 2026-12-14. Scope: `domain/{outbreak_rules,alert_templates,simulation}.py`, `services/{weather,
alert_notify,simulation,scans}.py`, `api/v1/{alerts,simulation}.py`, decision hunk in `api/v1/scans.py`,
config (VAPID, weather), migration 0006 + Supabase SQL, `scripts/seed.py`, alerts page notice.
Method: **author's own review** (not yet the independent `/security-review` pass; run it before
`make gate PHASE=8`).

| Area | Checked | Result |
|---|---|---|
| Human approval | fan-out only from an approved alert, claimed once with `notified_at`; drafts never reach farmers | OK (tests) |
| Consent | latest `push_alerts` answer per farmer; withdrawn = no notification | OK (test) |
| Alert text | fixed templates; validator (label, numbers, chemicals, links, length); failing text stored as NULL | OK (101 unit tests) |
| SSRF | weather via allow-listed client; push endpoints: https, port 443, no user-info, fixed push-service hosts | OK (tests) |
| Secrets at rest | push endpoint/keys AES-GCM (purpose `push_subscription`), lookup by HMAC; VAPID private key only from env, never logged | OK |
| Privacy | weather per division, never a farm; notifications carry ids + template text only; map hides cells < 5 and rounds totals | OK (tests) |
| Tenancy | map, notifications, simulation scoped to the caller's tenant; simulation 404 for real admins and anonymous | OK (matrix) |
| **Abuse of the public demo admin** | `/demo/session` gives DEMO_ADMIN to anyone, and simulation runs were limited only by the generic `admin` rule (300/min): unbounded synthetic rows | **Fixed**: `simulation` rule 10/hour + global cap of 20 stored runs under an advisory lock (`simulation_limit`, test added) |
| Concurrency | 10 parallel decisions → one 200, nine 409, one audit row | OK (test) |

Known limit (not a vulnerability): Web Push is not active (no `pywebpush` pinned, no service worker); in-app only.
Open findings: none. No UNRESOLVED-HIGH.
