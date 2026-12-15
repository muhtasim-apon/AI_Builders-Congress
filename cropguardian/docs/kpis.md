# KPIs: definitions, sources and owners

Owner of this page and of the script: **Taeen** (business analyst, data scientist).
Script: [`backend/scripts/kpi_report.py`](../backend/scripts/kpi_report.py). It writes
`ml/reports/kpi-<date>-<tenant>.json` with the commit hash. A KPI value may appear on a screen, in the
README or in the pitch **only** if it comes from one of those files (honesty rule, spec §0.2). Until a
file exists for the real tenant, the app keeps saying "Not yet measured".

## How to run
```bash
# a role that reads across row-level security (migrator or a read-only reporting role);
# put it in the environment, never on the command line
export KPI_DATABASE_URL=...
cd backend && python scripts/kpi_report.py --tenant demo --days 30
```
The connection is read-only. Only counts, rates and percentiles leave the database: no user, scan,
phone number or location below the division. Demo-tenant files are labelled **SIMULATED / DEMO
DATA**. Scans made by the simulation runner (`sim_run` set) are left out of the scan KPIs.

## Definitions
| KPI | Formula | Source columns | Owner | Why it matters |
|---|---|---|---|---|
| Photos checked | count of scans in the window | `scans.status` | Taeen | volume; denominator of the rates below |
| Abstain ("not sure") rate | not_sure ÷ all scans | `scans.status` | Taeen | too high means farmers get no answer; too low may mean overconfidence |
| "Not sure" by reason and division | count per (`reason`, `region_code`) of not_sure scans | `scans.reason`, `scans.region_code` | Taeen; `model_error` goes to Apon | separates provider failures (`model_error`) from bad photos (`poor_image`) and honest abstentions (`low_confidence`, `unknown_disease`, `not_rice`, `not_a_plant`) |
| Helpful-feedback rate | "This helped" ÷ all feedback answers | `advice_feedback.helpful` | Taeen, with Raisa | the only farmer-side signal of advice quality; shown as "none yet" (not zero) when nobody answered |
| Latency p50 / p95 | median and 95th percentile of the scan round trip | `scans.latency_ms` | Apon | a slow answer on a weak connection is often no answer |
| Advice source mix | count per `advice_source` (`llm`, `static_card`, `none`) | `scans.advice_source` | Salwa, Raisa | a high share of static cards means the model's answers fail validation or the budget is hit |
| Alerts drafted, approved, rejected | count of `outbreak_alerts` per status | `outbreak_alerts.status` | Apon | how often the outbreak rule fires and how often a person agrees |
| Reviewer decision time (median) | `decided_at − created_at` of decided alerts | `outbreak_alerts` | Apon | a slow decision delays the warning |

## What these KPIs are not
- They count **app outputs**, not confirmed field cases. A diagnosed photo is not a confirmed disease.
- They say nothing about the accuracy of the vision model. That needs a labelled test set
  ([model cards](ai/model-cards/README.md)).
- No KPI here measures field losses. The pilot that would is designed in
  [evaluation/field-loss-reduction.md](evaluation/field-loss-reduction.md).

## Open checks
- **"Not sure" all in one division (handoff T3, 15 Dec 2026):** on the live demo tenant every
  not-sure scan of the last 30 days was in Dhaka. Run the script on the hosted database and read
  `not_sure_by_reason_and_division`. If `model_error` dominates, report provider timeouts to Apon.
  If `poor_image` or `not_rice` dominates, the team's test photos (taken in Dhaka) are the likely cause.
- New admin tiles ("healthy", "helpful %") are added only from these definitions (UI: Sara).
