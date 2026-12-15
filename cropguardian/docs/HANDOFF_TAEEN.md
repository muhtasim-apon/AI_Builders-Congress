# Handoff for Taeen: live check of AI/ML and what to fix (15 Dec 2026)

Owner: **Taeen** (data science: datasets, statistics, KPIs). Checked by Claude in Chrome on the live
Vercel app (all three demo roles), plus the repo. Demo data only; no real farmer data was touched.

Honesty rules still apply to everything below (`.claude/skills/cropguardian-safety`): a number may
appear in the app, README or pitch **only** if a committed script produced it into `ml/reports/`
with the commit hash. Until then the UI keeps saying "Not yet measured".

---

## 1. What works on the live app (checked 15 Dec 2026, 21:40–22:10 BST)

| Area | Check | Result |
|---|---|---|
| API | `/health/ready` | ✅ `{"db":"ok","redis":"ok"}`, under 1 s |
| Demo sign-in | farmer, reviewer, admin | ✅ all three open their home pages |
| Photo check (vision AI) | leaf photo → diagnosis | ✅ result in about 11.5 s (`latency_ms` 11552), model `muse-spark-1.3`, prompt `vision_v2+advice_v1` |
| Cited advice (RAG) | blast advice | ✅ 5 steps in Bangla, 5 BRRI citations with page numbers, no chemical names, "not reviewed by an agronomist" label |
| Feedback | "This helped" | ✅ saved |
| Listen (text-to-speech) | Bangla advice | ⚠️ plays, but this Chrome has **no Bangla voice** (see 4.2) |
| Follow-up agent | typed question about the photo | ⚠️ answers, but repeats the scan advice (see 4.1) |
| History | past photos | ✅ list loads |
| Area alerts | farmer view | ⚠️ works, but shows **overlapping duplicate alerts** (see T2) |
| Reviewer | division chart, table, decided list | ✅ |
| Admin | 30-day tiles, chart, approved alerts | ✅ tiles add up: 128 photos = 49 diagnosed + 37 not sure + 42 healthy |
| Trust Centre | honesty text, sources, limits | ✅ says "a hosted Meta AI model" (the Llama 4 fix is live) |
| Console / network | errors | ✅ no console errors |

## 2. Is AI/ML actually in the product? (straight answer)

**In the live app (working):**
- Vision AI: a **hosted** Meta model reads the photo and returns label + self-reported confidence;
  `backend/app/domain/decision.py` turns it into diagnosed / healthy / not sure (abstain below 0.60).
- RAG: BRRI factsheet chunks, keyword retrieval with a disease filter, LLM rewrite, validator that
  checks every number against the source.
- Voice/text agent, outbreak rule v1 (3 cases / 7 days / division, human approval), weather risk band.

**Built but not live:** hybrid retrieval with the e5-small int8 embedder (Salwa's part; needs the
Supabase SQL + Render switch and more memory).

**Not done (Taeen's ML rows):**
- `ml/` has the data pipeline only: download, verify (SHA-256), extract, taxonomy, EDA for D1
  (1,560 images, 4 classes) and D2 (`ml/reports/eda/`).
- **No split file, no trained classifier, no evaluation, no calibration.** `ml/README.md` says so:
  "No model has been trained and no metric exists yet."
- So the app has **no measured accuracy** of any kind, and the confidence band is uncalibrated.

## 3. What Taeen should fix (in order)

### T1. Measure the vision model (highest value; nothing else gives us a real number)
Why: during the check a **drawn cartoon leaf** (canvas picture, not a photo) was diagnosed as
**"Rice blast, High confidence"**. The model's confidence is self-reported, so we cannot say how
often it is wrong.

Do:
1. Make `ml/configs/split_v1.csv`: a held-out test split from D1 + D2 with pHash near-duplicate
   groups kept on one side (planned 18 Oct, never done). Map labels with `ml/configs/labels.yaml`.
2. Write `ml/cg_ml/evaluation/hosted_eval.py`: sends each test image through the **same** code path
   as the app (`process_image` re-encode, `vision_v2` prompt, `decision.decide`), with the daily LLM
   budget cap respected and a `--limit` flag. Only public dataset images, never farmer photos.
3. Output `ml/reports/eval/hosted-vision-<date>.json` with: commit hash, split id, n per class,
   accuracy, macro-F1, per-class recall, confusion matrix, abstain rate, and **accuracy on
   non-abstained answers**.
4. Calibration: reliability table by band (high/medium), ECE. Then pick `ABSTAIN_BELOW` and
   `HIGH_FROM` (`backend/app/domain/decision.py:16-17`) **from the data** and record it in
   `DECISIONS.md`.
5. Add an out-of-distribution set (drawings, non-rice leaves, blurry, dark) and report how often the
   app abstains on them. Target: it should say "not sure" on drawings.

Acceptance: report file committed; Trust Centre "Not yet measured" is replaced only by numbers from
that file, with the split id and date shown.

### T2. Duplicate overlapping alerts (statistics bug, visible to farmers)
Seen live: the farmer Alerts page and Admin home show **four** approved "Brown spot, Dhaka" alerts
at once (31, 26, 11 and 6 photos, "last 4–7 days").

Cause:
- `backend/app/services/scans.py:734-738`: the upsert only merges into an existing **draft**
  (`ON CONFLICT ... WHERE status = 'draft'`). After a reviewer approves, the next scan in the same
  rolling window creates a **new** draft with the cumulative count, which gets approved again.
- `backend/app/services/scans.py:827`: `list_alerts` returns every alert from the last 60 days, with
  no "latest per disease + division" and no expiry when the 7-day window ends.

Fix (suggested):
- When an approved alert exists for the same (tenant, disease, division) and its window overlaps
  now, **update its case count** (or create a draft only if the count grew by a set factor, e.g. 2×),
  instead of a new alert.
- Farmer view: show only the latest alert per (disease, division) and hide alerts whose
  `window_end` is older than 7 days. Reviewer/admin can still see history.
- Tests: `tests/unit/test_outbreak_rules.py` and an API test: approve → 3 more scans → still
  **one** visible alert with the new count.
- Then clear the old demo alerts (demo admin "clear", per `HANDOFF_TESTING` 4.9).

### T3. High "not sure" rate, all in one division
Live numbers (demo data, last 30 days): 37 of 128 photos (29 %) were "not sure", and **all 37 are in
Dhaka**; every other division has 0. Probably test photos, but it needs a check.
Do: break "not sure" down by `reason` (`model_error`, `not_rice`, `poor_image`, `low_confidence`,
`unknown_disease`, `not_a_plant`) with a small script over the scans table (demo tenant only), and
write the result in `docs/datasheets/`. If `model_error` is large, tell Apon (provider timeouts).

### T4. Define and show the KPIs (business analyst part)
Nothing defines our KPIs today. Write `docs/kpis.md` with formula, source column and owner for:
abstain rate, helpful-feedback rate (`scans.my_feedback`), p50/p95 latency (`latency_ms`; one live
check was 11.5 s), advice source mix (`advice_source` llm / static / none), alerts drafted vs
approved vs rejected, reviewer decision time. Then a script that computes them into
`ml/reports/kpi-<date>.json`. The admin page currently shows photos / diagnosed / not sure only;
add "healthy" and "helpful %" tiles **only** from that script's definitions (ask Sara for the UI).

### T5. Validate the outbreak rule on the simulations
`GET /api/v1/admin/simulations` lists scenarios S1… with `expected_drafts`. Write a script that runs
`outbreak_rules.clusters` on each scenario and reports expected vs produced drafts (precision /
recall of drafts). Label the result "simulated, not field data". The 3 / 7 days / division values are
team-chosen and not validated; say so in `DECISIONS.md` until this runs.

## 4. Found during the check, for other owners (FYI, not Taeen's)

1. **Raisa:** the follow-up agent ignored the question ("how do I stop blast spreading to the next
   field?") and replied with the same scan advice. It should answer the question from the retrieved
   chunks or say the sources don't cover it.
2. **Sara:** "Listen" on the result page speaks Bangla with no Bangla voice installed; the Ask page
   shows a hint about installing one, the result page doesn't.
3. **Sara:** on `/demo` the buttons wait behind "Verifying…" (proof-of-work CAPTCHA). Solving takes
   about 0.5 s, but `frontend/src/lib/captcha.ts` yields with `setTimeout(0)` every 500 tries, and
   Chrome throttles timers in a background tab, so a farmer who switches apps can wait 30–60 s.
   Solve in a Web Worker (or yield far less often).
   Also: `/staff` is headed "Staff registration" but it is a sign-in form; "Your devices" shows the
   date as `12/15/2026, 10:12:34 PM` instead of the app's `15 Dec 2026` style.
4. **Sara:** the Trust Centre "Limits" block shows raw keys (`abstain_below`, `outbreak_rule`,
   `image_retention`) instead of translated labels.
5. **Sara/Raisa:** with the UI in English, the advice steps still show only in Bangla. Decide if that
   is intended (Bangla-first) and, if so, say it on screen.
6. **Apon:** admin KB endpoints (`/api/v1/admin/kb/*`) return 404 live because that code is not
   pushed yet; expected until the push.
7. Once, the first "View as a farmer" click ended on `/review` showing the demo page; could not
   reproduce. Watch for it.
8. **Done 15 Dec (D-072):** the admin demo is no longer public; admin is staff-only (live after push).

## 5. Test data I created (demo tenant, synthetic, wiped automatically)
One scan (drawn leaf, Dhaka, "Rice blast"), one helpful feedback, one follow-up conversation.
