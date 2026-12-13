# Voice agent: deploy handover for Apon (sync plan step S5)

From Raisa, Sun 13 Dec 2026. Branch `raisa/voice-agent` (head `2401c3d` or later). Deadline: demo on
the public URL Mon 14 Dec, deploy window 08:00-10:00 BST.

## 1. What happened (2 minutes)

- Raisa and Apon both built a voice backend in parallel. After a part-by-part comparison
  (`docs/plans/phase-13-voice-backend-comparison.md`) Raisa chose **your backend** (DECISIONS D-052):
  Sarvam STT, the phone's own audio formats, photo in a turn, `/me/consents`, your question bank.
- Raisa's own backend, her WAV converter and her migration `0006` are **dropped** (history only).
  **Do not run any `0006` SQL** — it no longer exists on the branch.
- Raisa's branch merged `main` (your PR #58) and keeps `backend/` and `infra/` exactly as on `main`,
  plus two small additions in your files (below). It **merges into `main` with no conflicts**.

## 2. What the PR adds on top of `main`

| Area | Change |
|---|---|
| Farmer screen `/app/ask` (frontend, new) | Voice + text questions, consent sheet, question buttons, advice card with read-aloud and sources, officer card (call button only when `call_centre` is set), share preview, offline outbox (same Idempotency-Key on resend), "add a leaf photo", 90 s poll cap, delete all. Entry buttons on the farmer home and on a scan result (`?scan=<id>`). Built only on your contract `phase-13-voice-api-contract.md`. |
| `backend/app/services/voice_agent.py` | **Additive:** advice turns return `disease: {code, bn, en}` (`null` otherwise), so the screen can name the disease when there is no photo. **Please ack in the sync log** (contract change). |
| `backend/app/domain/voice_policy.py` | `scrub` also masks phone numbers spoken as 7+ digit words; text is NFC-normalised (also before risk words). 5 new tests. |
| `frontend/src/main.tsx` | Bug fix: the app now starts in the saved language after a reload (it always started in Bangla). |
| `e2e/journeys/voice.spec.ts`, `backend/scripts/e2e_seed_voice.py` | 5 Playwright journeys x bn/en at 360 px; seed script refuses unless `CG_ENV=test`. |
| Docs | `DECISIONS.md` D-047..D-052 (append only; your lines unchanged), `PROGRESS.md`, sync-log row, `docs/security-reviews/phase-13.md`. |

Verified locally on your backend (Docker test DB): backend **1160 passed / 1 skipped** (gunicorn
`fcntl` on Windows); frontend **313/313** (`tokens.test.ts` fails only on a CRLF checkout, also on
`main`); tsc, eslint, CSP-compat, budgets, `check_i18n` (566 keys), honesty, forbidden, layers OK;
**E2E 10/10** with `STT_PROVIDER=fake` (real webm upload from Chromium's fake mic, production CSP
injected, 0 violations).

## 3. Deploy steps (in this order)

1. **PR**: open `raisa/voice-agent` → `main` on GitHub, check CI is green, merge.
2. **Supabase** (SQL Editor, as owner): run `infra/supabase/0005_voice.sql` **once**. Then check
   read-only:
   ```sql
   SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class
    WHERE relname IN ('voice_conversations','voice_turns');           -- both true, true
   SELECT tablename, policyname FROM pg_policies
    WHERE tablename IN ('voice_conversations','voice_turns') ORDER BY 1,2;  -- 8 policies
   SELECT pg_get_constraintdef(oid) FROM pg_constraint
    WHERE conname = 'consents_purpose_check';                         -- includes voice_processing
   ```
   Then open the Supabase advisor: no new warnings.
3. **Sarvam dashboard first**: opt out of training on inputs and set the shortest retention.
4. **Render** (API service → Environment), after the merge has deployed:
   - `STT_API_KEY` = Sarvam subscription key (secret; never paste it anywhere else)
   - `STT_PROVIDER=sarvam`, `STT_DAILY_CALL_CAP=300` (already in `render.yaml`)
   - `VOICE_MODE=live` (or `text_only` if the key is not ready: typing works, no audio)
   - Never `STT_PROVIDER=fake` (production refuses to start with it in a live mode).
5. **Vercel**: deploys from `main` by itself. `frontend/vercel.json` already sends
   `Permissions-Policy: ... microphone=(self) ...` (from your PR #58).

## 4. Smoke test (about 10 min)

1. `GET https://<api>/health/ready` → OK.
2. Response headers of the site and the API contain `microphone=(self)`; CSP unchanged.
3. Demo farmer on a laptop: home → "কথা বলে প্রশ্ন করুন" → type "পাতায় দাগ পড়েছে" → a question
   with buttons → tap an option → advice with sources and "কৃষিবিদ এখনো যাচাই করেননি".
4. Type "পুরো জমি মরে যাচ্ছে" → hand-over card, office guidance, no call button (no verified number).
5. With `VOICE_MODE=live`: tap "বলতে চাপুন" → consent sheet → agree → speak 5 s → "আপনি বলেছেন:"
   with Sarvam's text. Render log shows `stt` lines with provider/status/latency only (no words).
6. Raisa then repeats 3-5 on a real phone over mobile data (sync plan S5 "done when", plan.md P9/M4).

## 5. If something goes wrong

- Turn voice off at once: `VOICE_MODE=off` on Render (every voice route answers 404, the screen
  says "switched off"). No redeploy needed.
- Sarvam failing or too slow: `VOICE_MODE=text_only` (typing keeps working), or
  `STT_PROVIDER=browser` (the phone's own recogniser; consent text covers it).
- Frontend problem only: revert the merge commit on `main`; the backend is identical to your PR #58.

## 6. Still open (not blocking the deploy)

- **Your ack** of the additive `disease` field (sync-log row, Sun 13 Dec).
- Two findings in your code, not changed by Raisa: `GET /consents/texts` does not list
  `voice_processing` (contract §2 says it does; the screen reads `/me/consents`, which works), and the
  static advice card says "ছবিটি দেখে" (from the photo) even for word/answer advice.
- A full `/security-review` of the voice backend from `main` (no review file exists for it yet;
  Raisa's addendum in `docs/security-reviews/phase-13.md` covers only her changes).
- Raisa: Bangla review of `clarify_questions.json` + consent text (S2), 5+ clips for the live test,
  real-phone acceptance (P10/P12), demo (P14).
- Not verified yet: a real Sarvam call, photo-in-a-turn end to end (needs the hosted vision model),
  Bangladeshi speech quality on `bn-IN`.
