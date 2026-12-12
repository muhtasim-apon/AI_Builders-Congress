# Voice agent: backend handover to Raisa (sync point S3)

> From Apon's side (backend P2-P6, built by Claude in Apon's session). For Raisa (frontend P7 and
> tests). Plan: `phase-13-voice-sync.md`. API: `phase-13-voice-api-contract.md` (the only thing the
> frontend may depend on). Decision: `DECISIONS.md` D-044. Written Sat 12 Dec 2026, evening (BST).

## 1. State

| Part | State |
|---|---|
| Backend P2-P6 | Built and tested locally. **Not committed or pushed** (Apon pushes). Not deployed. |
| Hosted | Nothing voice-related is live yet: migration `0005` is not in Supabase, `VOICE_MODE` is `off`. |
| Speech-to-text | Sarvam `saaras:v4` code is ready; **no real call has been made yet** (no key). Locally a fake returns a fixed sentence. |
| Clarifying questions | 5 starter questions in `backend/app/data/clarify_questions.json`, **waiting for your Bangla review (S2)**. |
| Voice consent text | `backend/app/core/consent_texts.py`, purpose `voice_processing`, **waiting for your Bangla review (S2)**. |

## 2. Run it locally with no key (switch your mocks to the real API)

1. Pull Apon's branch once he has pushed it.
2. Nothing to set: the local stack (`docker-compose.yml`) defaults to `VOICE_MODE=live` and
   `STT_PROVIDER=fake`. `fake` answers every clip with `পাতায় বাদামি দাগ দেখা যাচ্ছে` (no network, no
   cost) and is refused in production. To change it, put `VOICE_MODE=...` / `STT_PROVIDER=...` in
   `cropguardian/.env` and run `make up` again.
3. `make up` (stack on https://localhost, runs migration `0005`) then `make dev` (http://localhost:5180).
4. Sign in as the demo farmer. Grant voice consent once:
   `PUT /api/v1/me/consents {"purpose": "voice_processing", "granted": true}`.
   Typing (`text`) works without it; `audio` answers `403 consent_required` until it is granted.
5. Without an LLM key locally, the model is "unavailable". The agent then still asks the curated
   questions, and advice falls back to the verbatim BRRI static card, so every screen can be built.

Modes to try (in `cropguardian/.env`, then `make up`):

| Setting | What the phone sees |
|---|---|
| `VOICE_MODE=off` | `GET /voice/status` says `off`; every other voice route answers 404. Hide the feature. |
| `VOICE_MODE=text_only` | `audio_types: []`; audio answers `422 audio_not_accepted`; typing works. |
| `VOICE_MODE=live` + `STT_PROVIDER=fake` | full journey with the fixed sentence |
| `STT_PROVIDER=sarvam` with no key | audio turns end `failed` / `stt_unavailable` (the "type instead" path) |

## 3. What the tests prove (so you don't need to re-test it in the UI)

`backend/tests/api/test_voice_api.py` (46 end-to-end tests through the real app, Postgres and Redis):
the whole journey (voice → question → tapped answer → cited advice); the model being unavailable
(still asks, then static card); the second "not sure" handing over and closing the conversation; risk,
dose and "I want a person" words handing over without calling the model; prompt injection (RT1, RT4,
RT5, RT6, RT8) never giving a chemical, an alert or an invented question; off-topic and non-rice; a photo
turn creating a normal scan; asking about an existing scan; another farmer's ids answering 404;
10 parallel sends with one `Idempotency-Key` making 1 turn; every upload and validation error code;
the 20-per-hour limit; all three modes; speech errors; a stuck turn reported as `timeout`; the daily
purge deleting only expired conversations; the transcript stored encrypted; no words, phone numbers or
names in logs or in what the model is sent.

Also: `test_voice_rls.py` (17, database row-level security), `test_voice_policy.py` (66, the decision
rules), `test_stt_service.py` (51, Sarvam client), `test_llm_intent.py` (14), the authorization matrix
(every voice route × 7 kinds of user), `test_body_limit.py` (13), `test_purge_voice_job.py` (5).

## 4. Things the frontend must do (from the contract, the easy-to-miss ones)

- Poll `GET /voice/turns/{id}` every 2 s; stop after 90 s. Show `transcript` as soon as `status` is
  `transcribed`.
- Keep the `Idempotency-Key` with the outbox item; resend with the SAME key after a network drop
  (answers `200`, nothing runs twice, does not count against the limit). After `failed` / `timeout`, use
  a NEW key.
- `question.options[].id` goes back as `answer_option_id`; only options of the LAST question are
  accepted (`422 answer_invalid` otherwise).
- After `escalate` the conversation takes no more turns (`409 conversation_closed`): start a new one.
- `diagnosis.status = "not_sure"` with a `reason` means the photo was not usable; the answer still
  comes from the words.
- Record at most `max_seconds` (30) and `max_audio_bytes` (1 MiB); send one of `audio_types`.
  The server checks the file's first bytes, not its label.
- Always show "কৃষিবিদ এখনো যাচাই করেননি" (`reviewed_by_agronomist: false`) and `synthetic` (DEMO DATA)
  where it is true.
- `help/contacts` has `call_centre: null`: show the office guidance only, never a hard-coded number.

## 5. Changes after S1 (also in the Sync log)

`poor_image` is gone (a bad photo never fails a turn); `timeout` added; `diagnosis` gains `status`,
`reason`; new HTTP codes `415 unsupported_image_type`, `413 payload_too_large` (photo),
`422 text_invalid`, `422 audio_not_accepted`, `422 idempotency_key_invalid`, `429` on new
conversations. `backend/openapi.json` is regenerated.

## 6. What Raisa sends back

| When | What |
|---|---|
| S1' (now overdue if not sent) | recorder MIME types that work on your phones; Bangla TTS yes/no |
| S2 Sun 13 Dec 12:00 | Bangla edits to `clarify_questions.json` (questions + options) and the voice consent text |
| S5 Mon 14 Dec | 5+ Bangla clips (≤ 30 s) for the first live Sarvam test |
| any time | i18n keys you need from the backend side, in the Sync log |

## 7. Apon's deploy steps (S5; for reference)

1. Push; Render deploys (voice stays `off`, nothing changes for users).
2. Supabase SQL Editor: run `infra/supabase/0005_voice.sql` (it refuses to run unless the database
   is at `0004`, and sets it to `0005`).
3. Sarvam dashboard: opt out of training on inputs and shorten retention; create the API key.
4. Render env: `STT_API_KEY` (secret), then `VOICE_MODE=text_only` → smoke test → `VOICE_MODE=live`.
5. Demo farmer on a phone over mobile data: one of Raisa's clips through the full journey.
6. To switch off at any moment: `VOICE_MODE=off`.
