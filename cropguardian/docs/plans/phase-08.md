# Phase 8 — Alerts: weather, templates, fan-out, map, simulation (Apon, built 2026-12-14)

Skills loaded: cropguardian-safety, cropguardian-ui (alerts page notice). Decisions D-055.
Already done: outbreak rule v1 (≥ 3 reports / division / 7 days), draft → reviewer approve/reject with step-up, audit (D-034).

## Built
| Gantt item | What exists now | Tests |
|---|---|---|
| Weather risk band | `services/weather.py` (Open-Meteo, allow-listed client, 3 h Redis cache, None on any failure) + pure `outbreak_rules.risk_band` (team-authored humidity/rain rule, labelled) → `risk_band`, `weather` on drafts; unknown never blocks a draft | `tests/unit/test_alert_weather.py` |
| Templates + validator | `domain/alert_templates.py`: fixed bn/en sentences, "unverified" label, numbers must match the row, no chemicals/links | same file |
| Concurrent decisions | existing atomic UPDATE proven: 10 parallel → one 200, nine 409, one audit row | `tests/api/test_alerts_p8_api.py` |
| Fan-out | `services/alert_notify.py`: after approval only, once (`notified_at` claim), to same-tenant farmers who scanned in the division in 30 days and whose latest `push_alerts` consent is yes; in-app notification + Web Push when VAPID + `pywebpush` exist | same file |
| Notifications / push API | `GET /me/notifications`, `POST /me/notifications/{id}/read`, `GET /push/vapid-key`, `POST /push/subscribe`, `POST /push/unsubscribe` (endpoint host allow-list, encrypted at rest, removed after 3 failures) | same file, authz matrix |
| Map summary | `GET /map/summary?days=7|30`: own tenant, cells < 5 shown as "<5", every other cell and the total rounded down to a multiple of 5 | same file |
| Simulation | pure `domain/simulation.py` S1–S4 (seeded); `/admin/simulations` run/status/SSE/clear, demo admin only (real admin and anonymous: 404); 10 runs/hour + at most 20 stored runs; `scripts/seed.py --simulate S1` | `tests/unit/test_simulation_domain.py`, API tests |
| Farmer UI | unread-alert notice + weather band on the alerts page | `frontend/src/app/pages/alerts.test.tsx` |
| DB | migration 0006 + `infra/supabase/0006_feedback_alerts_sim.sql` (tested on a fresh 0005 DB; schema identical to Alembic) | migration up/down/up |

## Exit checks
- S1 produces exactly 1 draft, S2 0, S3 2, S4 0, deterministic per seed → **met**.
- Nothing reaches a farmer before approval → **met** (test).
- Real Web Push to a phone → **not verified**: `pywebpush` is not in the pinned requirements and no service worker push handler exists yet; delivery is in-app only until both are added (D-055).
