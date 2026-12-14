# Handoff: testing Kaktarua yourself (Apon + Raisa work, 14 Dec 2026)

Live app: https://infinityaibuildfest-prototype-five.vercel.app
API (behind Vercel's `/api` proxy): https://cropgurdian-backend.onrender.com

The Render free instance sleeps. Open `/health/ready` on the API first and wait until it shows
`{"db":"ok","redis":"ok"}` (up to a minute) before testing anything else.

---

## 1. What the latest change adds (D-057)
- **Phone notifications for approved alerts:** `pywebpush` on the server, `frontend/public/sw.js` on
  the phone, and an alert-settings card on the Alerts page. They stay **off** until you set the VAPID
  keys (section 3).
- **Alert consent switch:** the farmer can turn on "আমার বিভাগের সতর্কতা আমাকে জানান" on the Alerts page.
  Before this, a farmer who skipped it at sign-up could never receive alerts.
- **Voice read-aloud choice:** now stored with the other UI preferences. This fixes the
  `check_forbidden` failure in the merged voice page.
- **Load tests:** k6 scripts that work against a real stack (captcha, Origin, session handling);
  the measured local numbers are in `docs/RUNBOOK.md`.
- **Backup instructions:** the RUNBOOK backup step was fixed (`--no-privileges` lost every app grant),
  and the restore was rehearsed locally.

## 2. Push, merge, and confirm the deploy
1. Commit and push `apon`, then merge to `main` as before (PR, or merge locally and push `main`).
2. On Render, wait for the deploy of the new commit to be **Live**. It installs the new push
   packages, so the build takes a little longer.
3. On Vercel, wait for the new deployment to be **Ready**.
4. Check that `https://infinityaibuildfest-prototype-five.vercel.app/sw.js` shows JavaScript, not
   the app's HTML. That proves the rewrite fix works.

## 3. Optional: turn on phone notifications
Without this, everything works and alerts arrive inside the app only. To enable push:
1. On your own computer, run `npx web-push generate-vapid-keys`. It prints a public key (87
   characters) and a private key (43 characters).
2. On Render → `cropgurdian_backend` → Environment, set all three variables, then save and deploy:
   - `VAPID_PUBLIC_KEY`: the public key
   - `VAPID_PRIVATE_KEY`: the private key (a secret; never commit it or paste it in chat)
   - `VAPID_SUBJECT`: `mailto:` followed by a team email address
3. If a key is mistyped, the server refuses to start and the deploy log names the variable (never
   its value). Fix it and save again.

## 4. Test script (about 20 minutes)
Use a phone in Chrome, or desktop Chrome. Open the site → **ডেমো** (demo) → pick a role. The demo
allows 10 sessions per hour per network.

### A. Farmer: scan and advice
1. Demo → **Farmer**. Home shows the purple "ডেমো ডেটা" bar.
2. **ছবি** (photo) → take or upload a rice-leaf photo.
   - Expected: a diagnosis with a confidence band, advice with BRRI sources, and the "not reviewed by
     an agronomist" line. A low-quality photo gives the "not sure" card instead of a guess.
3. On the result, answer "এই পরামর্শ কাজে লেগেছে?" (was this advice useful?).
   - Expected: thanks message. A second answer is refused.

### B. Farmer: voice agent (Raisa)
1. **আরও** (more) → ask a question, or open `/app/ask`.
2. Tap an example: "পাতার আগা হলুদ হয়ে শুকিয়ে যাচ্ছে" (leaf tips turning yellow and drying).
   - Expected: a follow-up question with answer buttons, quickly (live stream, no waiting).
3. Tap an answer.
   - Expected: advice for a disease (e.g. bacterial leaf blight), BRRI fact-sheet sources with page
     numbers, no chemical brand names, and the SIMULATED/demo label.
4. Hold the mic and speak a question in Bangla (2 min max).
   - Expected: it is transcribed (Sarvam) and answered the same way.
5. Turn off the read-aloud switch, reload the page.
   - Expected: it stays off. That is the D-057 change.

### C. Alerts: the full outbreak flow (Apon)
1. As **Farmer**, open **সতর্কতা** (alerts).
   - Expected: the new settings card. Turn on "আমার বিভাগের সতর্কতা আমাকে জানান" (tell me about
     alerts for my division).
   - If VAPID is set: a second switch, "ফোনে নোটিফিকেশন" (phone notifications), appears. Turn it on
     and allow notifications.
   - If VAPID is not set: the line "সতর্কতা অ্যাপের ভেতরে দেখাবে" (alerts will show inside the app).
2. Open a new browser window (or sign out) → Demo → **Admin**. Open DevTools → Console and run:
   ```js
   const s = await (await fetch('/api/v1/auth/state')).json();
   const r = await fetch('/api/v1/admin/simulations/S1', {method: 'POST', credentials: 'include',
     headers: {'Content-Type': 'application/json', 'X-CSRF-Token': s.csrf_token}, body: '{}'});
   console.log(r.status, await r.json());
   ```
   - Expected: `201` with 1 draft. A second run of S1 gives `409`.
   - If it says the run limit is reached, clear old runs first:
     `fetch('/api/v1/admin/simulations', {method:'DELETE', credentials:'include', headers:{'X-CSRF-Token': s.csrf_token}})`.
3. Demo → **Reviewer** → review → the draft (SIMULATED, "যাচাই করা হয়নি" = unverified) → approve →
   confirm.
   - Expected: approved. Approving again gives "already decided".
4. Back as **Farmer** on Alerts.
   - Expected: "আপনার বিভাগের জন্য ১টি নতুন সতর্কতা এসেছে।" (1 new alert for your division) and the
     approved alert card. If push is on, the phone also shows a notification; tapping it opens the
     Alerts page. "পড়া হয়েছে" (mark read) clears the notice.
5. Sign out as farmer while push is on.
   - Expected: that phone stops receiving alerts. Sign in again and turn it on to re-subscribe.

### D. Things that must be refused
| Try | Expected |
|---|---|
| Farmer opens `/admin` or `/api/v1/admin/simulations` | 404 (the admin area is hidden) |
| Signed out, open `/api/v1/map/summary` | 401 |
| `/api/v1/map/summary?days=3` as farmer | 422 (only 7 or 30) |
| Approve with the reviewer twice | 409 |
| Map counts | Cells under 5 show "<5"; every count of 5 or more is a multiple of 5 |

### E. Clean up after testing (optional)
As demo admin: `DELETE /api/v1/admin/simulations`. This removes simulated scans, all demo alerts
and demo alert notifications. It keeps consents, feedback and voice conversations.

---

## 5. Gantt checklist (Apon + Raisa; presentation excluded)
Legend:
- ✅ verified on the live site
- ☑️ verified by automated tests or a local run
- ⚠️ built but needs a person, a key or hosting
- ❌ not done

### Apon: backend, DB, deploy
| Day | Item | Status |
|---|---|---|
| 17 Oct P0 | Foundations, headers/CSP, DB roles, migrations, audit hash chain, hosted skeleton | ✅ |
| 18-19 Oct P1 | Models, RLS, sessions, CSRF, rate limits, authz, auth endpoints, captcha, 2FA, demo sessions | ✅ |
| 20-21 Oct P4 | Scan API, idempotency, inference → vision model (D-031/D-040), vertical slice live | ✅ |
| 22 Oct P8 | Review loop, outbreak rules, farmer notification | ✅ |
| 23 Oct P8 | Engine, weather, templates and validator, approval row lock, concurrent approvals → one wins | ✅ approval; ☑️ race (pytest + k6); ⚠️ weather shows "unknown" on Render (Open-Meteo 429 from Render's shared IP) |
| 24 Oct P8 | Fan-out + **Web Push** + in-app; k-anon map; simulation S1-S4 + SSE; demo seed | ✅ in-app, map, S1, SSE; ☑️ push (real library, offline); ⚠️ push on a real phone needs VAPID (section 3) |
| 25 Oct P8 | S1 via API, approve as reviewer, push to phone; ZAP baseline | ✅ S1 → approve → farmer; ⚠️ phone push; ❌ ZAP not run (disk full, section 6) |
| 26 Oct P11 | k6 + thresholds, chaos script | ☑️ k6 smoke, read mix and decision race passed locally (RUNBOOK capacity); ❌ chaos not run (needs the 3-replica stack) |
| 27 Oct P11 | ZAP full, schemathesis, OWASP + LLM Top 10, capacity table, rollback rehearsal, prod config validation | ☑️ schemathesis, OWASP table, config validation, capacity (local); ❌ ZAP; ❌ rollback rehearsal |
| 28 Oct P12 | Final deploy + smoke, demo seeded, keep-warm, backup + restore drill, runbook | ✅ deploy/smoke/demo; ☑️ restore drill on the local DB (found and fixed a grants bug); ⚠️ Supabase drill needs your DB password |
| 29 Oct P12 | Readiness, submission checklist, public URLs from a phone | ⚠️ yours (section 4 is the phone check) |
| All phases | Independent `/security-review` + `make gate PHASE=6/8/11` | ⚠️ only Claude's self-review so far |

### Raisa: agent, Bangla (presentation excluded)
| Day | Item | Status |
|---|---|---|
| 17 Oct P2 | Bangla style guide, bn.json first | ✅ (i18n check: 594 keys, bn = en) |
| 18 Oct P6 | Advice prompt, JSON schema, 20 golden Q&A | ☑️ (team-authored, not expert-reviewed) |
| 19 Oct P6 | Agent tools, follow-up prompt, PII scrub | ✅ follow-up questions live |
| 20 Oct P6 | LLM adapter: fallback model, timeouts, retries, cost accounting | ✅ cost logged live (`usage_in`, `usage_out`, `cost_usd`); ☑️ fallback switch tests; never needed live yet |
| 21 Oct P6 | Prompt v1 on the golden set; Bangla quality review | ☑️ offline 20/20; ⚠️ `--live` run needs the Meta key locally (`python scripts/eval_golden.py --live`, ≤ 20 calls) |
| 22 Oct P6 | Agent loop + SSE progress + polling fallback; feedback endpoint | ✅ |
| 23 Oct P6 | Three people rate fluency for all 7 classes; `docs/AGENT.md` | ⚠️ the human fluency rating; ☑️ AGENT.md written (Raisa to read) |
| Voice | Spoken questions through Sarvam | ✅ tested by Apon on 14 Dec |
| 24-29 Oct | Pitch, deck, video, submission | out of scope |

## 6. Still open, and who does it
1. **Disk space (this laptop):** drive C: filled up when the 3.5 GB OWASP ZAP image was downloaded,
   and Docker Desktop stopped. Free a few GB, then in Docker Desktop → Troubleshoot → *Clean / Purge
   data* (or delete the `zaproxy/zap-stable`, `grafana/k6` and `cg-api-push-check` images). Then
   `make zap` can run.
2. **VAPID keys on Render:** section 3, if you want phone push for the demo.
3. **Supabase backup drill:** RUNBOOK → *Backup and restore drill*, with your database password.
4. **Live golden eval:** `cd backend && python scripts/eval_golden.py --live` with the Meta key set.
5. **Fluency rating:** three people read the advice for all 7 diseases aloud. Record it in
   `docs/AGENT.md`.
6. **Security review and gates:** `/security-review`, then `make gate PHASE=6`, `8` and `11`.
7. **Keep-warm before judging:** set `HOSTED_API_URL` and run the keep-warm workflow 15 minutes
   before (RUNBOOK → *Keep-warm*).

## 7. Claude's live check after this merge (14 Dec 2026, 14:20-14:30 BST)
Deployed: Render `85587d7` (PR #67) live 14:19; Vercel serves the new bundle.

| Check | Result |
|---|---|
| `/health/ready` on Render | ✅ `{"db":"ok","redis":"ok"}` |
| `/sw.js` on Vercel | ✅ 200, `application/javascript`, `Cache-Control: no-cache`, `Service-Worker-Allowed: /`, push handler present (not the SPA HTML) |
| New code in the live bundle (push settings, `voiceAutoRead`) | ✅ |
| Alerts settings card (farmer) | ✅ shows; consent switch saves on the server both ways (off → reload → off, on → reload → on) |
| Without VAPID | ✅ `vapid-key enabled=false`, phone switch hidden, "alerts show inside the app" line shown |
| Demo admin runs S1 | ✅ 201, 8 reports, 1 draft, `synthetic=true` |
| Reviewer approves in the review screen (confirm dialog) | ✅ "Decision saved"; draft moved to *Approved* |
| Fan-out (Render log) | ✅ `alert_fan_out in_app=1`, no push attempt, no `push_failed` |
| Farmer sees it | ✅ new-alert notice + SIMULATED / "possible outbreak, unverified" card; *Mark as read* → unread 0 |
| Voice agent on this deploy | ✅ example question → follow-up over the live stream (SSE) |
| Refusals | ✅ farmer → admin simulations 404; anonymous → admin 404, map 401; `days=3` 422 |
| Map rounding | ✅ every count a multiple of 5 (0, 10, ...) |
| Read-aloud switch | ⚠️ hidden on this desktop Chrome (no Bangla voice), as designed; test it on your phone (4.B step 5) |
| Phone push | ⚠️ not testable until VAPID keys are set (section 3) |

Found and fixed locally (needs one more push): the English notice said "1 new alerts"; it now reads
"New alerts for your division: 1". Bangla was already correct.

Left on the live demo account: two approved SIMULATED Dhaka alerts, the farmer's alert consent on,
and voice conversations, all labelled demo/SIMULATED. Clear the alerts with section 4.E if you want
an empty start.
