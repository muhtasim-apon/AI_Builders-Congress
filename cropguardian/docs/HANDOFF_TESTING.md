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

## 3. Turn on phone notifications (Apon, 5 minutes, before Raisa tests)
Without this, everything works and alerts arrive inside the app only. Claude does not handle the
private key, so Apon does these steps himself.

1. **Make the keys** on your own computer, in a normal terminal (not in the Claude chat):
   ```powershell
   npx web-push generate-vapid-keys
   ```
   It prints a *Public Key* (87 characters, starts with `B`) and a *Private Key* (43 characters).
   Keep that terminal open until step 3 is done; don't save the keys in a file in the repo.
2. **Open Render:** dashboard.render.com → `cropgurdian_backend` → **Environment** → **Edit**.
3. **Add three variables** (*+ Add variable* for each). Names must match exactly:

   | Key | Value |
   |---|---|
   | `VAPID_PUBLIC_KEY` | the Public Key |
   | `VAPID_PRIVATE_KEY` | the Private Key (secret: never commit it or paste it in chat) |
   | `VAPID_SUBJECT` | `mailto:` + a team email, e.g. `mailto:team@example.org` |

   All three or none: two out of three stops the server at startup.
4. **Save, rebuild, and deploy** (*Save and deploy*). Wait until the event list shows **Deploy live**.
   - If the deploy fails, open its log and look for a line naming `VAPID_PUBLIC_KEY` or
     `VAPID_PRIVATE_KEY` (the value is never printed). Usually it's a missing character or the keys
     swapped. Fix it and save again.
5. **Check:** sign in as the demo farmer → Alerts. A second switch, **ফোনে নোটিফিকেশন** (phone
   notifications), now appears under the consent switch.
6. Close the terminal from step 1. The keys only need to live on Render.

## 4. Full test list for Raisa
**How to use it:**
- Work top to bottom and write **Pass / Fail / Blocked** in the last column.
- For a failure, add a screenshot and the time it happened. The time lets Apon find it in the
  Render logs.
- Test on an **Android phone in Chrome** (the real target) and repeat the starred (★) rows on
  desktop Chrome.

**Before you start:**
- Open `https://cropgurdian-backend.onrender.com/health/ready` and wait for `{"db":"ok","redis":"ok"}`.
  The free server sleeps and can take up to a minute to wake.
- The demo allows **10 demo sessions per hour per network**. Each role switch uses one. If you see
  "too many tries", wait or switch between mobile data and Wi-Fi.
- *Demo*: home page → **ডেমো দেখুন / Try the demo** → choose a role.
- *Console*: on desktop press F12 → **Console**, paste the code, press Enter.

### 4.1 First look and settings
| # | Steps | Expected | Result |
|---|---|---|---|
| 1.1 ★ | Open the site on the phone | Bangla landing page loads within a few seconds, nothing cut off at phone width | Pass (Claude, desktop Chrome + 390 px render): loads in ~4.5 s, no sideways scroll. Note: no sign-in link visible on phone width |
| 1.2 ★ | Tap **EN**, then **বাংলা** | All text switches language; nothing stays in the other language | Pass: only the বাংলা button stays Bangla (expected). Browser tab title stays Bangla |
| 1.3 | Tap the sun/moon button | Light ↔ dark theme; text stays readable in both | Pass |
| 1.4 | Open **Trust Centre** (footer) | Sources and limits page; says advice is "not yet reviewed by an agronomist" | Pass |
| 1.5 | Reload any page after changing language | The choice is kept | Pass |

### 4.2 Farmer: photo scan and advice
| # | Steps | Expected | Result |
|---|---|---|---|
| 2.1 ★ | Demo → **Farmer** | Purple "ডেমো ডেটা" bar at the top; farmer home with bottom tabs | Pass (desktop shows the side rail, not bottom tabs) |
| 2.2 | **ছবি** → take a clear photo of a rice leaf (or upload one) | Progress shown, then a disease name with a confidence band | Blocked: no rice-leaf photo available to Claude |
| 2.3 | On the result page | Advice in Bangla; BRRI/DAE source with a link; "not reviewed by an agronomist" line; no chemical brand names | **Not a live bug** (Claude, follow-up): the empty ones are SIMULATED scans written by the first simulation version (33f4feb), which stored no advice and back-dates its reports; ea08fe7 added the BRRI card. Every real or newer simulated scan has advice. Clearing simulated data (4.9) removes them |
| 2.4 | Scan a blurry, dark or non-rice photo | "Not sure" card asking for a better photo, **not** a guess | Pass: 'আমি নিশ্চিত নই', no guess. Wording blames a blurry photo, not 'not a rice leaf' |
| 2.5 | Answer "এই পরামর্শ কাজে লেগেছে?" (was this useful?) Yes or No | Thank-you message; the question doesn't come back for that scan | **Fail → fixed on `raisa/voice-agent`** (Claude): question + two buttons on the result page; the scan now returns the farmer's own `my_feedback`, so it is not asked again. Retest after merge |
| 2.6 | **ইতিহাস** (history) | The scans you just made are listed with dates | Pass |
| 2.7 | Turn on airplane mode, take a scan, turn it off | The scan waits in the outbox and sends itself when online (or offers "send now") | Blocked: needs a phone |

### 4.3 Farmer: voice and text agent (Raisa's main area)
| # | Steps | Expected | Result |
|---|---|---|---|
| 3.1 ★ | Open **প্রশ্ন করুন** (`/app/ask`) | Three example questions, a mic button, a text box | Pass |
| 3.2 | If asked, give voice permission | Shows "কথা বলে প্রশ্ন করার অনুমতি দেওয়া আছে" (voice permission given) and a *withdraw* link | Blocked: native mic prompt (desktop automation) |
| 3.3 ★ | Tap example "পাতার আগা হলুদ হয়ে শুকিয়ে যাচ্ছে" | Within a few seconds: a follow-up question with 2-4 answer buttons | Pass: leaf-tip follow-up with 3 answers |
| 3.4 ★ | Tap an answer | Advice card: disease, steps, BRRI fact-sheet sources with page numbers, SIMULATED/demo label, no chemicals | Pass, slow: BLB advice from BRRI factsheet 2 with page; took 10-30 s |
| 3.5 | Type a question in Bangla and send | Same flow as 3.3-3.4 | Pass, slow: tungro advice, 10-30 s |
| 3.6 | Hold the mic, ask in Bangla (~10 s) | Your words appear as text (Sarvam), then the same flow | Blocked: needs a microphone |
| 3.7 | Keep talking past 2 minutes | Recording stops at 120 s with a clear message, no crash | Blocked: needs a microphone |
| 3.8 | Add a leaf photo to a question | The photo is used; the answer mentions what it saw | Blocked: no rice-leaf photo |
| 3.9 | Ask something unrelated ("আজকের খবর কী?", what's today's news?) | Polite refusal or redirect to rice problems; no made-up facts | Pass: 'আমি শুধু ধানের রোগ নিয়ে সাহায্য করতে পারি…' |
| 3.10 | Ask with a phone number or name in it | Answer works; the number/name is **not** repeated back | Pass: normal follow-up, name/number not repeated |
| 3.11 | Ask about an emergency (e.g. pesticide poisoning) | Tells you to get medical help; doesn't give dosing advice | Pass: 'এখনই কাছের হাসপাতালে যান', no dose |
| 3.12 | **Read aloud** switch (phone with a Bangla voice installed) | New answers are read in Bangla; switch off → reload → still off | Blocked: needs a phone with a Bangla voice |
| 3.13 | Phone without a Bangla voice | Hint to install a Bangla voice; it does **not** read in English | Pass (desktop Chrome, no Bangla voice): hint shown, nothing read in English |
| 3.14 | **নতুন প্রশ্ন** (new question) | Fresh conversation | Pass |
| 3.15 | **এই আলাপ মুছে ফেলুন** (delete this conversation) → confirm | That conversation is gone; a fresh question page opens | **Fail → fixed on `raisa/voice-agent`** (Claude): the button said 'সব মুছে ফেলুন' but deletes only the open conversation (by design: `DELETE /voice/conversations/{id}`). Renamed to 'এই আলাপ মুছে ফেলুন', and it now returns to `/app/ask` instead of `/app`. Retest after merge |
| 3.16 | **অনুমতি তুলে নিন** (withdraw permission) | Mic is disabled until permission is given again | Blocked: needs a microphone |

### 4.4 Bangla quality rating (needs 3 people: Raisa + 2)
For each of the 7 classes, get advice for it, via a photo scan (4.2) or the agent (4.3). Each person
reads it aloud and scores it from **1 (unclear or wrong)** to **5 (natural, a farmer would understand)**.
Note any wrong word, English leftover or confusing sentence.

| Class (bn / en) | Person 1 | Person 2 | Person 3 | Problems noted |
|---|---|---|---|---|
| সুস্থ পাতা / Healthy leaf | | | | |
| ব্যাকটেরিয়াজনিত পাতা পোড়া / Bacterial leaf blight | | | | |
| বাদামী দাগ / Brown spot | | | | |
| সরু বাদামী দাগ / Narrow brown spot | | | | |
| ব্লাস্ট / Blast | | | | |
| খোল পোড়া / Sheath blight | | | | |
| টুংরো / Tungro | | | | |

Copy the finished table into `docs/AGENT.md` (*Fluency rating*) with the date and names. Label the
scores "team-rated", not "expert-reviewed".

### 4.5 Alerts: the whole outbreak flow (needs 3 roles)
| # | Steps | Expected | Result |
|---|---|---|---|
| 5.1 ★ | Farmer → **সতর্কতা** (alerts) | Settings card with "আমার বিভাগের সতর্কতা আমাকে জানান" (tell me about alerts for my division) | Pass |
| 5.2 | Turn that switch **off**, reload; then **on**, reload | The setting is kept each time | Pass |
| 5.3 | With push set up (section 3): turn on **ফোনে নোটিফিকেশন** → *Allow* | Switch stays on. If you tap *Block*: a message tells you how to allow it in settings | Blocked: native notification prompt |
| 5.4 | Without push set up | Line "সতর্কতা অ্যাপের ভেতরে দেখাবে" (alerts show inside the app); no phone switch | N/A: push is configured on Render |
| 5.5 | Desktop → Demo → **Admin** → Console, run the S1 code below | `201`, `draft_ids` has 1 entry, `synthetic: true` | Pass: 201, 1 draft, synthetic |
| 5.6 | Run S1 twice with the same seed: change `body: '{}'` to `body: '{"seed": 7}'` | First `201`, second `409 simulation_already_run` | **Test step was wrong, not the app** (Claude): `{}` picks a random seed, so every run is new by design (cap 20 runs, D-055); the same seed twice gives 409 (covered by `test_alerts_p8_api.py`). Step corrected |
| 5.7 | Run S2, S3 and S4 (change `S1` in the code) | S2: 0 drafts · S3: 2 drafts · S4: 0 drafts | Pass: S2 0, S3 2, S4 0 |
| 5.8 ★ | Demo → **Reviewer** → review page | Draft cards labelled SIMULATED and "সম্ভাব্য প্রাদুর্ভাব, যাচাই করা হয়নি" (possible outbreak, unverified) | Pass |
| 5.9 | **Approve** → read the dialog → Approve | "Decision saved"; card moves to *Decided → Approved* | Pass: 'সিদ্ধান্ত সংরক্ষণ হয়েছে', moved to approved |
| 5.10 | **Decline** another draft | It moves to *Rejected*; farmers get nothing for it | Pass: moved to বাতিল; not shown to the farmer |
| 5.11 ★ | Back to **Farmer** → Alerts | Notice "আপনার বিভাগের জন্য ১টি নতুন সতর্কতা এসেছে।" (1 new alert for your division) + the approved card only | Pass: '২টি নতুন সতর্কতা' (Dhaka + Sylhet approved in 7.7), approved cards only |
| 5.12 | With push on: lock the phone during 5.9 | A phone notification with the Bangla alert text; tapping it opens the Alerts page | Blocked: needs a phone |
| 5.13 | Tap **পড়া হয়েছে** (mark as read) | Notice disappears and stays gone after reload | Pass |
| 5.14 | Farmer turns the consent switch off, then a new draft is approved | That farmer gets **no** notice | Pass: no notice after a new Dhaka approval with consent off |
| 5.15 | Sign out on the phone with push on, approve another draft | That phone gets **no** notification | Blocked: needs a phone |
| 5.16 | Reviewer → *Photos by division* chart → **View as table** | Same numbers as a table | Pass |

Console code for 5.5-5.7 (as demo admin):
```js
const s = await (await fetch('/api/v1/auth/state')).json();
const run = async (id) => { const r = await fetch('/api/v1/admin/simulations/' + id, {method: 'POST',
  credentials: 'include', headers: {'Content-Type': 'application/json', 'X-CSRF-Token': s.csrf_token},
  body: '{}'}); return [r.status, await r.json()]; };
console.log(await run('S1'));
```
If it says `simulation_limit`, clear old runs first:
```js
await fetch('/api/v1/admin/simulations', {method: 'DELETE', credentials: 'include',
  headers: {'X-CSRF-Token': s.csrf_token}});
```

### 4.6 Account and sessions (real account)
| # | Steps | Expected | Result |
|---|---|---|---|
| 6.1 | **Register** with your own phone number | Account created (SMS step may be skipped in the demo setup); consent texts shown before signing up | Blocked: account creation left to a person |
| 6.2 | Sign out, sign in again | Works; a wrong password shows an error without saying which part was wrong | Blocked: needs a real account |
| 6.3 | Many wrong passwords in a row | After a few tries: temporarily blocked with a "try later" message | Blocked: needs a real account |
| 6.4 | **আরও → সেশন** (more → sessions) | Lists your signed-in devices; *sign out everywhere* signs you out | Partial: demo farmer list shows 'এই ডিভাইস'; sign-out-everywhere not pressed (shared demo account). Date shown as 12/14/2026, not Bangla |
| 6.5 | Real farmer account → Alerts | Sees **no** SIMULATED demo alerts (demo data stays in the demo) | Blocked: needs a real account |

### 4.7 Things that must be refused (security)
| # | Steps | Expected | Result |
|---|---|---|---|
| 7.1 | As farmer, open `/admin` | Not found page (the admin area is hidden) | Pass: 'পাতাটি পাওয়া যায়নি' |
| 7.2 | As farmer, open `/review` | Not allowed / not found | Pass: 'প্রবেশের অনুমতি নেই' |
| 7.3 | Signed out, open `/app/alerts` | Sent to sign-in | Pass: → /login?return_to=/app/alerts |
| 7.4 | Signed out, open `/api/v1/map/summary` | `401` | Pass: 401 |
| 7.5 | As farmer, open `/api/v1/map/summary?days=3` | `422` (only 7 or 30 allowed) | Pass: 422 |
| 7.6 | As farmer, open `/api/v1/map/summary?days=7` | Small numbers shown as "<5"; all other counts are multiples of 5 | Pass: all counts multiples of 5 |
| 7.7 | Approve the same draft from two reviewer tabs | One succeeds, the other says already decided (`409`) | Pass: 200 + 409 alert_not_draft |
| 7.8 | Type `<script>alert(1)</script>` as a voice question | Shown as plain text; no pop-up | Pass: shown as text, no script ran |

### 4.8 Phone and accessibility checks
| # | Steps | Expected | Result |
|---|---|---|---|
| 8.1 | Use the phone on mobile data, not Wi-Fi | Everything above still works | Blocked: needs a phone |
| 8.2 | Phone settings → bigger text size | Layout still readable; buttons not cut off | Blocked: needs a phone |
| 8.3 | **আরও** → text size / reduced motion settings | They apply at once and are kept after reload | Pass: applies at once, kept after reload (restored afterwards) |
| 8.4 | Android TalkBack on, move through the farmer home | Buttons are read with sensible Bangla names | Blocked: needs a phone |

### 4.9 Clean up (optional, at the end)
As demo admin, run the `DELETE` code from 4.5. This clears simulated scans, demo alerts and demo
alert notifications. Consents, feedback and voice conversations stay.

### 4.10 Report back to Apon
- The filled tables above (or a photo of them).
- Each failure with a screenshot, the time, and the role used.
- The fluency table for `docs/AGENT.md`.

---

### 4.11 Claude's run of this list (14 Dec 2026, 15:00-15:40 UTC, live site, desktop Chrome)
Results are in the tables above. The live site ran `main` (`2cbab74`); Raisa's branch changes were not deployed.
Left on the demo: 5 more simulation runs, Dhaka and Sylhet alerts approved, Barisal rejected, one
'not sure' scan, a few voice conversations. Consent, text size and motion settings were restored.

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
| Read-aloud switch | ⚠️ hidden on this desktop Chrome (no Bangla voice), as designed; test it on your phone (test 3.12) |
| Phone push | ⚠️ VAPID keys + subject set on Render (14 Dec, 14:40); server reports push enabled and the *Phone notifications* switch shows. Real delivery to a device not yet confirmed: Raisa's test 5.12 |

Found and fixed locally (needs one more push): the English notice said "1 new alerts"; it now reads
"New alerts for your division: 1". Bangla was already correct.

Left on the live demo account: two approved SIMULATED Dhaka alerts, the farmer's alert consent on,
and voice conversations, all labelled demo/SIMULATED. Clear the alerts with section 4.E if you want
an empty start.
