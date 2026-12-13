# Voice agent API contract (S1, frozen)

> The contract between **Apon's backend** and **Raisa's frontend** for the voice agent
> (`docs/plans/phase-13-voice-sync.md` §4 is the summary; this file is the detail).
> **Frozen Sat 12 Dec.** Any change needs a line in the sync plan's Sync log, agreed by both.
> Build the frontend against this file with MSW mocks; the backend will match it exactly.

## 0. Common rules

- Base path `/api/v1`. Same cookie session as the rest of the app (real or demo **farmer** only).
- Every POST/PUT/DELETE needs the existing `X-CSRF-Token` header (`lib/api.ts` already adds it).
- Errors use the existing problem format; read `code`, never `title`:
  ```json
  { "type": "https://cropguardian.invalid/problems/consent_required", "title": "Forbidden",
    "status": 403, "code": "consent_required", "request_id": "01JF..." }
  ```
- Times are UTC ISO-8601 (`2026-12-13T09:12:03.120000+00:00`); show them in Asia/Dhaka.
- `synthetic: true` on everything from the demo tenant: show the existing DEMO DATA label.
- Region codes are the existing divisions `BD-A` … `BD-H` (same list as scans).
- Nothing here ever contains a phone number, the audio, or the photo.

## 1. Feature status

`GET /api/v1/voice/status` (signed-in farmer). Call it before showing any voice button.

```json
{ "mode": "live", "stt": "sarvam", "max_seconds": 120, "segment_seconds": 28, "max_audio_bytes": 1048576,
  "audio_types": ["audio/webm", "audio/ogg", "audio/mp4", "audio/wav"],
  "consent_granted": false, "retention_days": 30 }
```

| `mode` | Meaning for the UI |
|---|---|
| `off` | Hide the feature completely (every other voice endpoint answers 404). |
| `text_only` | Show the text box and answer buttons; hide the microphone. |
| `live` | Microphone + text + buttons. |

`stt` is `sarvam` (server transcribes), `browser` (the phone's own speech recognition sends text
in `text`; never upload audio) or `fake` (local/tests only).

## 2. Consent (existing endpoint, new purpose)

Voice needs its own consent before any **audio** is sent. Text and button answers do not.

- Wording: `GET /api/v1/me/consents` includes purpose `voice_processing` (title/body in bn + en,
  `required: false`). `GET /api/v1/consents/texts` lists only the sign-up consents, so the
  registration form never asks about voice (corrected Sun 13 Dec; the screen reads `/me/consents`).
- Grant or withdraw: `PUT /api/v1/me/consents` `{"purpose": "voice_processing", "granted": true}`
  → `200 {"consents": [ ...same list as GET /me/consents... ]}`.
- After withdrawal, audio uploads answer `403 consent_required`; text still works.

## 3. Start a conversation

`POST /api/v1/voice/conversations` (JSON)

```json
{ "region_code": "BD-D", "scan_id": "0193b0a2-7c1e-7d4a-9f00-2b1c3d4e5f60" }
```

`scan_id` is optional (the "ask about this result" button on `/app/scan/:id`; must be the farmer's
own scan). Reply `201`:

```json
{ "id": "0193b0b4-1111-7aaa-8bbb-cccccccccccc", "status": "open", "region_code": "BD-D",
  "scan_id": "0193b0a2-7c1e-7d4a-9f00-2b1c3d4e5f60", "clarify_count": 0, "turns": [],
  "created_at": "2026-12-13T09:12:03+00:00", "expires_at": "2027-01-12T09:12:03+00:00",
  "synthetic": false }
```

Errors: `404 not_found` (scan not yours / feature off), `422 validation_error` (bad region),
`429 rate_limited` (more than 20 new conversations in an hour).

## 4. Send a turn

`POST /api/v1/voice/conversations/{id}/turns`, **multipart/form-data**, header
`Idempotency-Key: <uuid v4 made on the phone, stored with the outbox item>`.

| Field | When | Limits |
|---|---|---|
| `audio` (repeatable) | the farmer spoke (`stt` = `sarvam`) | one part per recorded piece of ≤ `segment_seconds` s (Sarvam takes ≤ 30 s per call), in order; at most ceil(`max_seconds` / `segment_seconds`) parts (more → `413 audio_too_large`); each ≤ `max_audio_bytes` and one of `audio_types`. The server transcribes every piece and joins the text; a silent piece is skipped |
| `text` | typed, or browser speech recognition | 1-500 characters |
| `answer_option_id` | the farmer tapped an option of the last question | must belong to that question |
| `image` | optional photo (same client resize as scans) | same rules as `POST /scans` |

Exactly one of `audio`, `text`, `answer_option_id` is required (`image` may go with any of them).

Reply `202` (new) or `200` (same `Idempotency-Key` again: the same turn, nothing re-run):

```json
{ "turn_id": "0193b0b4-2222-7aaa-8bbb-cccccccccccc", "status": "queued" }
```

Errors: `403 consent_required` (audio without voice consent), `404 not_found`,
`409 conversation_closed` (escalated/closed/expired: start a new one), `413 audio_too_large` /
`payload_too_large` (photo), `415 audio_type` / `unsupported_image_type` (checked by the file's first
bytes, not its label), `422 turn_empty` / `turn_ambiguous` (none or more than one of
audio/text/answer; blank text counts as none) / `text_invalid` (over 500 characters) /
`answer_invalid` (not an option of the last question, or nothing was asked) / `audio_not_accepted`
(`mode` is `text_only`, or `stt` is `browser`: send `text`) / `idempotency_key_invalid` (8-80 of
`A-Z a-z 0-9 _ -`; a UUID is fine) / `validation_error`, `429 rate_limited` (has `retry_after`
seconds; resending an already-sent key never counts).

## 5. Poll the turn

`GET /api/v1/voice/turns/{turn_id}`, every 2 s until `status` is `done` or `failed`
(stop after 90 s and show "the answer will arrive when the network returns"; a later GET still works).

| `status` | Show |
|---|---|
| `queued` | "শুনছি…" |
| `transcribed` | "আপনি বলেছেন: {transcript}" + "ভুল শুনেছে? আবার বলুন", then "উত্তর তৈরি হচ্ছে…" |
| `done` | by `action` (below) |
| `failed` | by `error_code` (below) |

Full turn shape (fields are always present; unused ones are `null`):

```json
{
  "id": "0193b0b4-2222-7aaa-8bbb-cccccccccccc",
  "conversation_id": "0193b0b4-1111-7aaa-8bbb-cccccccccccc",
  "seq": 1,
  "status": "done",
  "input": "audio",
  "transcript": "ধানের পাতায় বাদামি দাগ, চার পাঁচ দিনে বাড়তেছে",
  "action": "ask",
  "question": null,
  "diagnosis": null,
  "advice": null,
  "advice_source": null,
  "citations": [],
  "escalation": null,
  "error_code": null,
  "reviewed_by_agronomist": false,
  "kb_version": "kb-2026-11-20",
  "created_at": "2026-12-13T09:12:05+00:00",
  "synthetic": false
}
```

`input` is `audio` | `text` | `answer`. `transcript` is what the server understood (for `answer`
turns: the option's Bangla text).

### `action` values (when `status` = `done`)

**`ask`**: one clarifying question (at most 2 per conversation). Answer with `answer_option_id`.

```json
"question": {
  "id": "spot_shape",
  "text_bn": "দাগগুলো কি গোল বা ডিমের মতো, আর মাঝখানটা কি ধূসর?",
  "text_en": "Are the spots round or egg-shaped, and is the centre grey?",
  "options": [
    { "id": "spot_shape.round_brown", "text_bn": "গোল, মাঝখান বাদামি", "text_en": "Round, brown centre" },
    { "id": "spot_shape.eye_grey", "text_bn": "চোখের মতো লম্বাটে, মাঝখান ধূসর", "text_en": "Long and eye-shaped, grey centre" },
    { "id": "spot_shape.unknown", "text_bn": "জানি না", "text_en": "I don't know" }
  ]
}
```

**`advise`**: same advice object as a scan result, so the existing advice card and `useSpeech()`
read-aloud can be reused unchanged.

```json
"diagnosis": { "scan_id": "0193b0a2-7c1e-7d4a-9f00-2b1c3d4e5f60", "status": "diagnosed",
               "disease": "brown_spot", "disease_bn": "বাদামি দাগ রোগ", "disease_en": "Brown spot",
               "confidence_band": "medium", "reason": null },
"advice": {
  "summary_bn": "…",
  "steps_bn": ["…", "…", "…"],
  "chemical": null,
  "safety_bn": "…",
  "citations": ["brri-brown-spot-03"]
},
"advice_source": "llm",
"citations": [
  { "id": "brri-brown-spot-03", "source_id": "brri-brown-spot", "title": "…", "publisher": "BRRI",
    "url": "https://…", "page": 2, "excerpt": "…" }
]
```

`advice_source` is `llm` (checked by the validator) or `static_card` (verbatim BRRI text). The
static card's summary starts "ছবিটি দেখে…" only when a photo was diagnosed, otherwise
"আপনার বর্ণনা থেকে…". Advice turns also carry `disease: {code, bn, en}` (`null` on other actions)
so the screen can name the disease without a photo (Raisa's additive change, acked Sun 13 Dec).
`diagnosis` is present on any turn (any `action`) when there is a photo: one sent with this turn
(it becomes a normal scan, also in the farmer's history) or the scan the conversation was started
from; otherwise `null`. `diagnosis.status` is the scan's own status: `diagnosed` (then `disease` and
`confidence_band` are set) or `not_sure` with a `reason` (for example a dark or blurred photo: show
"ছবি পরিষ্কার নয়, চাইলে আবার তুলুন" and the answer still continues from the farmer's words). A photo
that cannot be read at all gives `diagnosis: null` and the turn continues from the words. Always show
"কৃষিবিদ এখনো যাচাই করেননি" (`reviewed_by_agronomist: false`).

**`not_sure`**: the agent could not tell. Offer: add a photo, say it again, or type it.

**`escalate`**: show the officer card (§7). The conversation becomes `escalated` (no more turns).

```json
"escalation": { "reason": "asks_for_human",
                "message_bn": "এ বিষয়ে একজন কৃষি কর্মকর্তার সাথে কথা বলা ভালো।",
                "message_en": "It is best to talk to an agriculture officer about this." }
```

`reason`: `not_sure_twice` | `risk_words` | `dose_question` | `asks_for_human` | `not_rice`.

**`out_of_scope`**: not about rice disease. Show `escalation.message_bn` (same object, reason
`off_topic`) and the existing "not rice" wording; the conversation stays open.

### `error_code` values (when `status` = `failed`)

| `error_code` | Show | Recovery |
|---|---|---|
| `unclear_audio` | "ঠিক বুঝতে পারিনি। আবার বলুন বা লিখে দিন।" | re-record or type |
| `stt_unavailable` | "এখন কথা লেখায় বদলাতে পারছি না। লিখে প্রশ্ন করুন।" | text path |
| `llm_unavailable` | "এখন উত্তর দিতে পারছি না" + officer card | try later |
| `cap_reached` | same as `llm_unavailable` | try tomorrow |
| `timeout` | "উত্তর আসতে দেরি হচ্ছে। আবার পাঠান।" | send again with a NEW `Idempotency-Key` (a turn still running after 3 min, e.g. the server restarted) |

Never a 500 for these: a failed turn is a normal `200` GET with `status: "failed"`.

## 6. Read, list, delete

- `GET /api/v1/voice/conversations/{id}` → the conversation (§3 shape) with `turns` filled
  (§5 shape, oldest first). For the History page and to resume after a reload.
- `GET /api/v1/voice/conversations` → `{"conversations": [ …§3 shape without turns, newest first, max 30… ]}`
- `DELETE /api/v1/voice/conversations/{id}` → `204`; the conversation and all its turns are gone.
- Another farmer's id, a missing id, or the feature off → `404 not_found` (never 403).

## 7. Help contacts (officer card)

`GET /api/v1/help/contacts?region=BD-D` (signed-in farmer)

```json
{ "region": "BD-D", "call_centre": null,
  "office_guidance_bn": "আপনার উপজেলা কৃষি অফিস / উপসহকারী কৃষি কর্মকর্তার কাছে যান।",
  "office_guidance_en": "Go to your Upazila Agriculture Office / Sub-Assistant Agriculture Officer." }
```

`call_centre` stays `null` until a number is verified from an official source (plan.md D5); when set:
`{"number": "…", "hours_bn": "…", "hours_en": "…", "source_url": "https://…"}`. Show a `tel:` button
only when it is not `null`. **Never hard-code a number in the frontend.**

## 8. Limits the UI should respect

| Limit | Value |
|---|---|
| Recording length | `max_seconds` from §1 (120): restart the recorder every `segment_seconds` (28) on the same microphone stream so each piece is a complete file, send all pieces in one turn, stop at `max_seconds` (changed Sun 13 Dec from a single 30 s clip) |
| Turns per farmer | 20 per hour, 60 per day (`429 rate_limited` with `retry_after`) |
| Clarifying questions | 2 per conversation |
| Conversation lifetime | `expires_at` (30 days) |
| Polling | every 2 s, give up after 90 s |

## 9. Mock data for MSW

Use the JSON above. A full happy path for tests: create conversation → turn 1 (`audio`) polls
`queued` → `transcribed` → `done` with `action: "ask"` → turn 2 (`answer_option_id:
"spot_shape.round_brown"`) → `done` with `action: "advise"`. Failure paths: turn with
`status: "failed", error_code: "unclear_audio"`; POST answering `403 consent_required`;
`GET /voice/status` with `mode: "off"`.
