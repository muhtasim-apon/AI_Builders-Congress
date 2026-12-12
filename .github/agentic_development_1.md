 Sync plan: Apon (backend) ↔ Raisa (agent content + frontend), voice agent +
 OTP bypass

 ▎ For Apon and Raisa. Companion to Raisa's plan.md (same phases P0-P14,
 ▎ same deadline
 ▎ Mon 14 Dec 23:59 BST). This file says who does what, when work is handed
 ▎ over, and the
 ▎ exact API contract both sides build against. All times Asia/Dhaka (BST).
 ▎ Written Sat 12 Dec ~19:30.
 ▎ On approval it is copied into the repo as
 ▎ docs/plans/phase-13-voice-sync.md.

 1. Context

 - SMS OTP: real SMS through BD Bulk SMS is deployed (74ff805), but the
   account waits for the
   provider's approval (~6 h) and SMS_API_TOKEN is not on Render yet. Until
   then nobody can verify a
   phone, so new farmers stay PENDING and cannot log in. → Part A:
   temporary, self-expiring OTP
   bypass so the whole app (including the voice work) can be tested now.
 - Voice agent (plan.md): Apon's part = the full backend P2-P6. Raisa's part
   = Bangla content,
   speech clips and phone tests, the frontend (P7), end-to-end and
   real-phone acceptance, demo.
 - Speech-to-text: Sarvam AI saaras:v4, bn-IN. Best Bangla accuracy in an
   independent
   1,001-clip benchmark (6.9% character error, ~1 s; next best Deepgram
   10.1%, Gemini 13.3%,
   ElevenLabs 14.7%, Google Chirp 2 21.9%, OpenAI 28.7%). REST, clips under
   30 s, accepts WebM/Opus,
   MP4/AAC, OGG and WAV (what phones record). ₹100 free credit (~200 min).
   Privacy: Sarvam trains
   on inputs unless you opt out, and keeps content 30 days by default: opt
   out and shorten retention
   before go-live.
 - Decision numbers: D-042 is already taken (SMS). The OTP bypass is D-043;
   plan.md's voice
   decision "D-042" becomes D-044. Raisa: please renumber it in plan.md.

 2. Who owns what

 ┌────────────────┬──────────────────────────┬────────────────────────┐
 │                │  Apon (backend; Claude   │     Raisa (Claude      │
 │      Area      │  implements in Apon's    │ implements in Raisa's  │
 │                │         session)         │        session)        │
 ├────────────────┼──────────────────────────┼────────────────────────┤
 │ OTP bypass     │ Backend + the one        │ Test it on her phone   │
 │ (Part A)       │ register-screen redirect │                        │
 ├────────────────┼──────────────────────────┼────────────────────────┤
 │ Database, RLS, │                          │ Reviews the Bangla     │
 │  consent       │ ✔                        │ consent text           │
 │ record (P2)    │                          │                        │
 ├────────────────┼──────────────────────────┼────────────────────────┤
 │ Agent policy + │                          │ Owns the Bangla        │
 │  question bank │ Code + starter questions │ wording of             │
 │  (P3)          │                          │ questions/options      │
 ├────────────────┼──────────────────────────┼────────────────────────┤
 │ STT + LLM      │ Sarvam integration,      │ Reviews prompt         │
 │ intent +       │ intent_v1, advice_v2     │ tone/Bangla; supplies  │
 │ prompts (P4)   │                          │ test clips             │
 ├────────────────┼──────────────────────────┼────────────────────────┤
 │ Agent pipeline │ ✔                        │ —                      │
 │  + jobs (P5)   │                          │                        │
 ├────────────────┼──────────────────────────┼────────────────────────┤
 │ API, authz,    │ ✔ (incl.                 │                        │
 │ limits,        │ frontend/vercel.json     │ —                      │
 │ headers (P6)   │ header line)             │                        │
 ├────────────────┼──────────────────────────┼────────────────────────┤
 │ Frontend       │                          │ ✔ (builds against the  │
 │ /app/ask (P7)  │ —                        │ contract in §4 and     │
 │                │                          │ mocks first)           │
 ├────────────────┼──────────────────────────┼────────────────────────┤
 │ Local E2E (P8) │ Backend fixes            │ Playwright journeys    │
 ├────────────────┼──────────────────────────┼────────────────────────┤
 │ Hosted deploy  │ Supabase SQL, Render     │ Smoke test on phone    │
 │ (P9, P12)      │ env, Sarvam key, merge   │                        │
 ├────────────────┼──────────────────────────┼────────────────────────┤
 │ Phone          │                          │                        │
 │ acceptance     │ Fixes                    │ ✔                      │
 │ (P10, P12),    │                          │                        │
 │ demo (P14)     │                          │                        │
 ├────────────────┼──────────────────────────┼────────────────────────┤
 │ Officer flow   │ Not started until both   │ —                      │
 │ (P11)          │ agree at S5              │                        │
 └────────────────┴──────────────────────────┴────────────────────────┘

 External accounts (Apon only): BD Bulk SMS approval + token; Sarvam signup,
 training opt-out,
 short retention, API key; Render env vars; Supabase SQL Editor for
 migration 0005.

 3. Sync timeline (handover points)

 #: S0
 When (BST): Sat 12 Dec 21:00
 Who hands over: Apon → Raisa
 What: Part A pushed + Render env set
 Done when: Raisa can register + log in on the live site with her own
   number
 ────────────────────────────────────────
 #: S1
 When (BST): Sat 12 Dec 23:30
 Who hands over: Apon → Raisa
 What: API contract frozen: docs/plans/phase-13-voice-api-contract.md
   (§4 + example JSON for every state)
 Done when: Raisa starts P7 against mocks (MSW), no waiting for the
   backend
 ────────────────────────────────────────
 #: S1'
 When (BST): Sat 12 Dec 23:30
 Who hands over: Raisa → Apon
 What: P1 spike results: which recorder formats work on her phones,
   Bangla TTS voice yes/no
 Done when: Apon's upload checks accept exactly those formats
 ────────────────────────────────────────
 #: S2
 When (BST): Sun 13 Dec 12:00
 Who hands over: Raisa → Apon
 What: Bangla review of clarify_questions.json + voice consent text
   (edits as a PR comment or file)
 Done when: Apon merges the wording before P5 tests are finalised
 ────────────────────────────────────────
 #: S3
 When (BST): Sun 13 Dec 17:30 (M2)
 Who hands over: Apon → Raisa
 What: Backend complete locally (STT_PROVIDER=fake works with no key);
   openapi.json regenerated
 Done when: Raisa switches her frontend from mocks to the local API
 ────────────────────────────────────────
 #: S4
 When (BST): Sun 13 Dec 23:59 (M3)
 Who hands over: Both
 What: Local end-to-end voice journey green
 Done when: Playwright journeys in plan.md P8 pass
 ────────────────────────────────────────
 #: S5
 When (BST): Mon 14 Dec 08:00-10:00 (M4)
 Who hands over: Apon
 What: Deploy: merge, Supabase 0005 SQL, Render VOICE_MODE=live + Sarvam
   key
 Done when: Demo farmer completes the voice journey on the public URL
   from a phone. Decide here whether P11 starts.
 ────────────────────────────────────────
 #: S6
 When (BST): Mon 14 Dec 16:00-18:30 (M6)
 Who hands over: Both
 What: Full acceptance on real phones
 Done when: plan.md §5 ticked
 ────────────────────────────────────────
 #: S7
 When (BST): Mon 14 Dec 21:00 (M7/M8)
 Who hands over: Both
 What: Freeze; demo
 Done when: Demo recorded

 If anything slips more than 1 h past its sync point, the late side writes
 it in the Sync log (§9)
 with a new time, so the other side can re-plan.

 4. API contract (frozen at S1; changes only by a Sync-log entry agreed by
 both)

 All JSON; errors use the existing problem format ({"code": "...", "title":
 ..., "status": ...});
 POSTs need the existing CSRF header and a signed-in farmer (real or demo)
 session.

 Endpoint: GET /api/v1/voice/status
 Request: —
 Reply: {mode: "off"|"text_only"|"live", stt: "sarvam"|"browser"|"fake",
   max_seconds: 30, max_audio_bytes}. Frontend hides the feature when
   off.
 ────────────────────────────────────────
 Endpoint: POST /api/v1/me/consents
 Request: {purpose: "voice_processing", granted: bool}
 Reply: {purpose, granted, version}
 ────────────────────────────────────────
 Endpoint: POST /api/v1/voice/conversations
 Request: {scan_id?: uuid, region_code: "BD-A".."BD-H"}
 Reply: 201 {id, status: "open", clarify_count: 0, created_at,
   expires_at}
 ────────────────────────────────────────
 Endpoint: POST /api/v1/voice/conversations/{id}/turns
 Request: multipart: audio? (≤ 30 s, ≤ max bytes), image? (same rules as
   scans), text? (≤ 500 chars), answer_option_id?; header
   Idempotency-Key: <uuid>
 Reply: 202 {turn_id, status: "queued"}; same key again → 200, same turn
 ────────────────────────────────────────
 Endpoint: GET /api/v1/voice/turns/{id} (poll every 2 s)
 Request: —
 Reply: {id, conversation_id, status, transcript?, action?, question?,
   diagnosis?, advice?, error_code?, synthetic}
 ────────────────────────────────────────
 Endpoint: GET /api/v1/voice/conversations/{id}
 Request: —
 Reply: conversation + its turns (same turn shape)
 ────────────────────────────────────────
 Endpoint: DELETE /api/v1/voice/conversations/{id}
 Request: —
 Reply: 204 (all its turns gone)
 ────────────────────────────────────────
 Endpoint: GET /api/v1/help/contacts?region=BD-X
 Request: —
 Reply: {call_centre: null | {number, hours, source},
   office_guidance_bn, office_guidance_en} (null until a number is
   verified)

 Turn status: queued → transcribed (the transcript is shown at once: "আপনি
 বলেছেন…") →
 done | failed. action (when done): ask | advise | not_sure | escalate |
 out_of_scope.
 - question: {id, text_bn, text_en, options: [{id, text_bn, text_en}]};
   answer with
   answer_option_id in the next turn. At most 2 questions per conversation.
 - advice: same shape as the scan result's advice (steps with BRRI
   citations, safety line,
   reviewed_by_agronomist: false), so the existing advice card and
   useSpeech() read-aloud are reused.
 - diagnosis: {disease, disease_bn, disease_en, confidence_band} when a
   photo was sent.
 - error_code (when failed): unclear_audio, stt_unavailable,
   llm_unavailable, cap_reached.

 HTTP errors: 403 consent_required (audio without voice consent; text still
 works) · 404
 not_found (missing, another farmer's, or VOICE_MODE=off) · 413
 audio_too_large · 415
 audio_type · 422 turn_empty (no audio, text or answer) / answer_invalid ·
 429 rate_limited.

 5. Working rules (to avoid conflicts)

 - Folders: Apon's session edits backend/, infra/,
   docs/plans/phase-13-voice-*,
   DECISIONS.md, and only the Permissions-Policy line in
   frontend/vercel.json. Raisa's session edits
   frontend/src/ and e2e/. Exception: Part A's small register-redirect in
   frontend/src/app/pages/auth.tsx
   (done before Raisa starts P7).
 - Shared files: frontend/src/i18n/bn.json / en.json → Raisa owns; Apon asks
   for keys in the
   Sync log. backend/app/data/clarify_questions.json → Apon owns the file,
   Raisa owns the wording.
   DECISIONS.md, PROGRESS.md, plan.md → append only, one line per entry,
   never rewrite the other
   person's lines.
 - Git: each person pushes their own work (Claude does not commit or push).
   Branches per
   CLAUDE.md: Apon track/platform, Raisa track/agent; small PRs to main,
   pull before starting
   each phase.
 - Contract first: the frontend never depends on backend internals, only on
   §4.

 6. Part A: temporary OTP bypass (Apon, now → S0)

 - backend/app/core/config.py: phone_verification: "sms"|"skip" (default
   sms) +
   phone_verification_skip_until. Production refuses skip without an expiry
   or with one more than 7
   days ahead; after the expiry it behaves as sms by itself.
 - backend/app/services/auth.py login() (~line 410): PENDING farmer +
   correct password + skip
   active → set ACTIVE, leave phone_verified_at NULL (bypassed accounts stay
   identifiable), audit
   event auth.phone_verification_skipped (existing events.record), normal
   session. Otherwise
   unchanged (403 verification_required).
 - backend/app/api/v1/auth.py register_farmer: reply verification_skipped
   while active, else
   otp_sent (global switch, so identical for every number: no
   account-existence leak).
 - frontend/src/app/pages/auth.tsx (~line 229): on verification_skipped go
   to /login with "অ্যাকাউন্ট
   তৈরি হয়েছে। এখন প্রবেশ করুন।" (bn.json first, then en.json).
 - Startup warning log phone_verification_skip_active; DECISIONS.md D-043;
   .env.example,
   infra/render.yaml, docs/DEPLOYMENT.md (on/off steps + SQL to list
   bypassed accounts:
   role='FARMER' AND status='ACTIVE' AND phone_verified_at IS NULL).
 - Tests: config refusals; skip on/off/expired; wrong password stays
   PENDING; staff/demo unaffected;
   register reply in both modes; frontend redirect.
 - Apon after pushing: once Render has deployed it, set
   PHONE_VERIFICATION=skip and
   PHONE_VERIFICATION_SKIP_UNTIL=2026-12-14T18:00:00Z (Tue 15 Dec 00:00 BST,
   just after the deadline).
   Not before the deploy: the old code refuses unknown values and will not
   start.
 - When BD Bulk SMS approves: set SMS_PROVIDER=bdbulksms + SMS_API_TOKEN,
   delete both
   PHONE_VERIFICATION* variables; Claude then tests a real OTP to Apon's
   number.

 7. Part B: voice backend P2-P6 (Apon, S1 → S3)

 Follows plan.md Appendix C. Differences: Sarvam STT, 30 s clip cap (Sarvam
 REST limit), the
 transcribed status, GET /voice/status, POST /me/consents, decision D-044.

 - S1 first: write the contract doc with example JSON for every state (from
   §4); export
   openapi.json with backend/scripts/export_openapi.py once routes exist
   (S3).
 - P2: backend/alembic/versions/0005_voice.py +
   infra/supabase/0005_voice.sql (voice_conversations,
   voice_turns, UNIQUE(user_id, idempotency_key), cascade, FORCE RLS copying
   the scans policies in
   0004_scans_alerts.py); consents.purpose gains voice_processing; new
   consent-text version in
   core/consent_texts.py.
 - P3: backend/app/domain/voice_policy.py (pure: next_action, scrub, risk
   words, budget 2);
   backend/app/data/clarify_questions.json (starter, "team-authored, not
   expert-reviewed").
 - P4: backend/app/services/stt.py (sarvam | browser | fake (test only);
   AllowListedClient,
   timeouts, 1 retry, breaker, Redis daily cap failing closed like
   LlamaService._within_cap, KB disease
   names as keyterms); LlamaService.intent() + prompts intent_v1.md,
   advice_v2.md; settings
   VOICE_MODE (default off), STT_*, VOICE_MAX_SECONDS=30,
   VOICE_RETENTION_DAYS=30;
   api.sarvam.ai on the allow-list; production refuses live+sarvam without a
   key.
 - P5: reusable diagnosis method extracted from services/scans.py (no
   behaviour change);
   services/voice_agent.py (STT → encrypted transcript via core/security.py
   encrypt() → scrub →
   photo diagnosis → intent → policy → kb_search → advice → advice_validator
   → static-card fallback);
   jobs/worker.py voice_turn (job id = turn id) + daily purge_voice with
   acquire_cron_lock.
 - P6: api/v1/voice.py registered in app/main.py; voice:* policies in
   core/authz.py +
   tests/security/authz_matrix.yaml; voice_turn rate limit; magic-byte
   checks for the formats from
   S1'; consent check; microphone=(self) in app/core/middleware.py:37,
   infra/nginx/security-headers.conf:8, frontend/vercel.json:27 + header
   test; env vars in
   infra/render.yaml, .env.example, docs/DEPLOYMENT.md; DECISIONS.md D-044;
   PROGRESS.md line.

 8. What Raisa can do right now (no backend needed)

 1. Renumber plan.md's "D-042" → D-044; note D1 answered (Sarvam) in plan.md
    §2.
 2. P1 spike on her phones: recorder MIME types, Bangla TTS voice → send to
    Apon by S1'.
 3. Record clips (at least 5 short Bangla questions; target 30) for the live
    Sarvam test at S5.
 4. Start P7 UI against MSW mocks built from §4 (turn states, question
    buttons, advice, errors,
    mic-denied, consent).
 5. Prepare the Bangla review slot for S2 (questions + consent text).

 9. Sync log (both append; newest last)

 ┌────────────────┬──────┬────────────────────────────────────────────┐
 │      When      │ Who  │   Note (slip, contract change, request,    │
 │                │      │                 decision)                  │
 ├────────────────┼──────┼────────────────────────────────────────────┤
 │ Sat 12 Dec     │ Apon │ Plan agreed; Part A starting.              │
 │ 19:30          │      │                                            │
 └────────────────┴──────┴────────────────────────────────────────────┘

 10. Verification (Apon's side)

 - Every phase: its own tests + full backend suite on the Docker test DB
   (baseline 845 passing),
   npm test for the Part A frontend change, ruff, mypy, bandit,
   check_forbidden.py,
   check_layers.py, check_honesty.py, check_rls.py; migration 0005 up → down
   → up.
 - Part A locally: register a throwaway test farmer on localhost → login →
   home with skip on;
   403 verification_required with it off. Hosted: Apon logs in with his
   number; Claude checks the
   Render log line and the account row (Supabase read-only).
 - Part B: idempotency (10 parallel same key → 1 turn), consent 403,
   VOICE_MODE=off → 404,
   oversize/wrong-type upload, other farmer → 404, purge only expired rows,
   prompt-injection cases
   RT1-RT8, transcript stored encrypted, no transcript/phone/audio in
   captured logs, the full fake-STT
   journey through the API (S3 proof for Raisa).
 - Live STT at S5: Sarvam key on Render (opt-out + short retention first)
   and one of Raisa's clips
   through the demo farmer session.
 - Risks: drive C: has only 2.1 GB free; Supabase 0005 SQL is run by Apon
   (the connector is
   read-only); Sarvam's Bengali model is trained as bn-IN, so Raisa's clips
   decide whether Bangladeshi
   speech is good enough (fallback: STT_PROVIDER=browser).
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌