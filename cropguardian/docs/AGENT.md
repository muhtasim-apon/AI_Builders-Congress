# Crop Guardian agent (Gantt P6; DECISIONS D-031, D-040, D-044, D-054)

How the advice and voice agent works **as built**. Paths are under `cropguardian/backend/app/`.
Nothing here has been reviewed by an agronomist; every answer says so.

## Pipeline
1. **Diagnosis** (`services/scans.py`): one re-encoded JPEG (EXIF/GPS stripped, ≤ 1024 px) goes to
   the Meta Model API vision model (prompt `vision_v2`). This is the photo exception recorded in
   D-031/D-040; no name, phone or location is sent with it. Low confidence → "not sure", no advice.
2. **Retrieval** (`domain/kb_search.py`): up to 8 chunks for the diagnosed disease from the versioned
   BRRI knowledge-base file (39 passages from 9 factsheets). No user-writable content. Hybrid search in
   Postgres is built but not live (`RETRIEVER=legacy`).
3. **Advice** (`services/llm.py`, prompt `advice_v1`, or `advice_v2` with the farmer's scrubbed
   question): JSON only, temperature 0.1, max 2,000 tokens. The chunks are passed as data.
4. **Validation** (`domain/advice_validator.py`): the reply must cite only retrieved chunks, carry no
   chemical/dose (`BLOCKED_TERMS`), link or phone number, use only numbers found in a cited chunk, and
   match the schema. A refused answer is asked for once more, naming the failed rules; then a **static
   card** built from the same chunks (`advice_source = static_card`). The farmer always gets cited, chemical-free advice.
5. **Voice turns** (`services/voice_agent.py`, `domain/voice_policy.py`): speech → text (Sarvam),
   PII scrub, intent (`intent_v1`, 400 tokens) as a *suggestion*; the code decides the action
   (ask one of the bank questions, advise, or hand over to an officer). At most 2 questions.

Prompts live in `ai/prompts/<name>_v<N>.md`; a change is a new version, never an edit in place.

## Model fallback and spend (D-054)
- `LLM_MODEL` is tried first. On a timeout, 429, 5xx or a reply with no valid JSON, the optional
  `LLM_FALLBACK_MODEL` is tried **once**. No fallback after: missing key, daily cap/budget reached,
  circuit breaker open, blocked host, or a 4xx other than 429 (a bad request would fail again).
- Both fail → `LlmUnavailableError` → static card (advice) or officer hand-over (voice).
- Every call is checked against `LLM_DAILY_CALL_CAP` and, when prices are configured
  (`LLM_COST_PER_1K_INPUT_USD` / `_OUTPUT_USD`), against `LLM_DAILY_BUDGET_USD` using the reply's
  `usage` tokens, counted in Redis (`cg:llm_cost_usd:<UTC date>`). Redis down → no call (fail closed).
  With prices at 0 no cost is invented; only the call cap applies.
- Logs carry the kind, model, tokens, cost and whether the fallback was used — never prompt text,
  transcripts or advice.

## Progress to the phone (D-054)
`GET /api/v1/voice/turns/{id}/events` streams Server-Sent Events (`status` on each change; `timeout`
after 90 s; keep-alive comments every 15 s). Owner only (404 otherwise), allowed `Origin` only,
max 3 open streams per user (Redis; 429 above, 503 if Redis is down). The phone uses `EventSource`
and slows its polling to 8 s while the stream is open; any stream problem falls back to polling.

## Feedback (D-054)
`POST /api/v1/scans/{id}/feedback` and `POST /api/v1/voice/turns/{id}/feedback`: helpful yes/no and
an optional fixed reason (`wrong_disease`, `unclear`, `not_practical`, `worked`, `other`) — no free
text. Only on advice the farmer actually received; one answer per target (changing it updates).
Staff see counts in `/scans-stats`. Feedback is never used to train or change a model automatically.

## Golden set (D-054)
`app/data/golden_qa.json`: 20 questions over the 9 KB diseases, **team-authored, not expert-reviewed**.
`python scripts/eval_golden.py` (offline: no model, static cards) or `--live` (needs the key; spends
up to 20 advice calls). It reports validator failures, whether the expected KB chunk was cited, and
chemical mentions, and writes `runs/eval/golden-<date>-<mode>.json`.

| Run | Answers | Validator failures | Expected chunk cited | Chemical-free | File |
|---|---|---|---|---|---|
| offline, 2026-12-14 | 20 static cards | 0 | 20/20 | 20/20 | `runs/eval/golden-2026-12-14-offline.json` |
| live | not run yet (needs the Meta key locally) | — | — | — | — |

The offline run checks the pipeline and the static cards, not the model's quality.

## Limits that protect farmers
- No tool use: the model cannot send alerts or messages or write data. Outbreak alerts need a human
  reviewer with step-up 2FA (P8, D-055).
- Never chemicals or doses; the farmer is sent to the Upazila agriculture office instead.
- Health emergencies, chemical questions, "whole field" reports and requests for a person are
  handed over by rule, without asking the model.

## Advice checks and cache (D-062)
See `docs/RAG.md`: answer formats `v1`/`v3`, the retry that names failed rules, the 24 h cache, and what was measured.
