# Security review: phase 13 voice agent (branch `raisa/voice-agent`), at plan.md P8

Date: 2026-12-13. Scope: the voice-agent diff so far (P2-P8): `api/v1/voice.py`, `services/voice_agent.py`,
`services/stt.py`, `domain/audio.py`, `domain/voice_policy.py`, voice config, authz/middleware/ratelimit
hunks, migrations 0005/0006 + Supabase SQL, the voice page, recorder, outbox and headers, plus the P8
test-only `STT_PROVIDER=fake`, `scripts/e2e_seed_voice.py` and `frontend/src/main.tsx` locale fix.
Method: `/security-review` (independent reviewer reading the code, then adversarial false-positive pass;
only findings with confidence >= 8/10 are reported).

**Result: no findings with confidence >= 8. No open high/medium findings.**

Controls confirmed:
- Voice routes are farmer-only (`voice:use`, owner_only) and run before body parsing; CSRF guard on all
  mutating routes including the multipart turn upload.
- `voice_conversations` / `voice_turns` use FORCE RLS (tenant + `app_uid()`), updates are system-only; a turn
  cannot attach to someone else's conversation (composite FK `(conversation_id, user_id)`, checked
  in `0005_voice.py`), and a linked scan must be the farmer's own.
- System-scope job code only uses ids from already-validated rows; `area_alerts` returns approved alerts
  for the turn's own tenant and region only.
- All SQL is parameterised; ids and option ids are pattern-checked (and DB CHECKs).
- STT goes through `AllowListedClient` (https in production); logs carry no transcript, audio or key; only
  the turn id is queued; transcripts are scrubbed and encrypted.
- `STT_PROVIDER=fake` cannot run in staging/production (validator refuses it, `configured` is false there,
  Render refuses non-production `CG_ENV`).
- No `dangerouslySetInnerHTML` / `innerHTML` / `eval` in `frontend/src`; React escaping applies.

Rejected candidates (score): cross-user turn insert (1), cross-user data via the system-scope job (2),
area alerts leak (1), turn read without `user_id` filter (RLS covers it) (1), idempotency-key
collision (1), fake STT in production (1), `stt_source` omitted on browser-transcribed text (2: client
honesty field, no server-side transfer), stored XSS (1), SSRF via STT URL (env-only) (1), PII in logs (1),
`microphone=(self)` (1). Excluded by category: prompt injection, test-only files, body-size limits (DoS).

Still to do before deploy (plan.md P13): review the full diff again, and check the hosted CSP and headers
over https.

## Addendum 13 Dec: after adopting Apon's backend (D-052)

The reviewed backend above was replaced by `main`'s (Apon, PR #58), which has no review file of its own. What changed on this branch since the review: the voice screen now calls the contract endpoints; uploads are the phone's own audio format (server checks magic bytes and size, unchanged); a leaf photo can go with a turn (`image`, same server checks as scans); `voice_policy.scrub` additionally masks phone numbers spoken as words and NFC-normalises text (also before risk words); advice turns return the disease code and names (KB data, no personal data). Inline review of these changes: no new sink (React text only, no `innerHTML`), no new endpoint, no new SQL, no logging of words/audio/photos. **A full `/security-review` of `main`'s voice backend is still owed before the deploy (plan.md P13).**
