# Plan: In-field phone support for farmers (Kakatarua / CropGuardian)

> **Status: AWAITING APPROVAL.** No code or configuration has been changed yet.
> Based on repository commit `826ab67` (after `git pull`). All times are **Asia/Dhaka (BST, UTC+6)**.
> Plan written: **Sat 12 Dec 2026, 19:00**. Deadline: **Mon 14 Dec 2026, 23:59**. The feature must be
> working, tested and deployed, with the end-to-end demo done, by then.
> On approval this file is copied to `docs/plans/phase-13-voice.md` (per `CLAUDE.md`).

---

## Milestones

| # | Milestone | Due (Dhaka) | Proof |
|---|---|---|---|
| M0 | External dependencies confirmed or fallbacks chosen | Sat 12 Dec 20:30 | Decision table (§2) filled in |
| M1 | Spike go/no-go: Bangla speech-to-text (STT), recording formats, Bangla voice | Sat 12 Dec 22:30 | `docs/plans/phase-13-voice-spike.md` results table |
| M2 | Backend complete (DB, agent, API) with tests green | Sun 13 Dec 17:30 | `pytest` green; authz matrix + RLS checks pass |
| M3 | **Working end-to-end flow locally** (voice → follow-up question → advice) | **Sun 13 Dec 23:59** | Playwright E2E green on the local stack |
| M4 | Release 1 (R1) deployed to the hosted demo tenant | Mon 14 Dec 10:00 | Public URL works from a real phone |
| M5 | Officer-contact flow (former R2 scope) working | Mon 14 Dec 16:00 | Officer test (§5, test C) passes locally |
| M6 | Full acceptance on real phones passed | Mon 14 Dec 18:30 | §5 checklist ticked |
| M7 | Code freeze; documentation complete | Mon 14 Dec 21:00 | Final deploy; `check_honesty.py` passes |
| M8 | **Final end-to-end demo** | Mon 14 Dec 21:00–22:00 | Demo recorded; buffer until 23:59 |

---

## Contents

1. [Rules for running the phases](#1-rules-for-running-the-phases)
2. [External dependencies and decision deadlines](#2-external-dependencies-and-decision-deadlines)
3. [Schedule overview](#3-schedule-overview)
4. [Phase checklists](#4-phase-checklists)
5. [Final acceptance tests](#5-final-acceptance-tests)
6. [Deliverable-to-phase map](#6-deliverable-to-phase-map)
7. [Appendix A: Decision and rationale](#appendix-a-decision-and-rationale)
8. [Appendix B: Farmer user journey](#appendix-b-farmer-user-journey)
9. [Appendix C: Technical design](#appendix-c-technical-design)
10. [Appendix D: Encryption and privacy design](#appendix-d-encryption-and-privacy-design)
11. [Appendix E: Error handling](#appendix-e-error-handling)

Legend: **[existing]** already in the repo · **[new]** to be created · **[change]** modification of existing code.

---

## 1. Rules for running the phases

- [ ] Phases run strictly in order. A phase starts **only** after every "Done when" check of the previous phase passes.
- [ ] If a check fails: fix it, rerun **the same** check, and record the failure in `PROGRESS.md`. Never weaken a test to make it pass (`CLAUDE.md`: fail closed).
- [ ] After you approve this plan, I move from one completed phase to the next **without asking for routine approval**.
- [ ] I **will** stop and ask you when:
  - a decision in §2 is due, or
  - a feature would have to be deferred or cut (I never defer a feature without asking you), or
  - a phase overruns by more than 50% of its estimate.
- [ ] Work happens on branch `raisa/voice-agent`, created from an up-to-date `main` (`git pull` first). Each phase ends with a local commit. Push + PR happen in Phase 9.
- [ ] Every phase runs its own tests **plus** the existing suite: `make test`, or `pytest` and `npm test` when Docker is unavailable. No regressions are allowed.
- [ ] Before deploy: `/security-review` on the full diff → `docs/security-reviews/phase-13.md`.

**Who does what**

| Role | Responsibilities |
|---|---|
| **Claude** | Implementation, tests, documentation |
| **Raisa** (you) | Decisions, Bangla content review, voice clips, real-phone testing, demo |
| **Owner (Apon)** | Supabase SQL, Render/Vercel settings, merging to `main` |

---

## 2. External dependencies and decision deadlines

**These are checked in Phase 0. Where a fallback means deferring or reducing a feature, I ask you first.**

| ID | Dependency | Blocks | Latest decision time | Recommended fallback |
|---|---|---|---|---|
| D1 | **Bangla STT provider account + API key** | P1 spike, P4, all server-side voice input | **Sat 12 Dec 21:00** | Browser speech recognition (`SpeechRecognition`, `bn-BD`) on Android Chrome. No key needed, but the browser vendor processes the audio, it is not available in every browser, and the consent text must say so. If that also fails: text + buttons only (**needs your approval**, because it defers voice input). |
| D2 | Whether Meta `muse-spark-1.3` accepts audio | Choice of a second vendor | Sat 12 Dec 22:30 (P1) | Use the STT provider from D1 |
| D3 | **Bangla text-to-speech (TTS) voice on test phones** | "Hear the advice" | Sat 12 Dec 22:30 (P1) | Server-side TTS (needs a provider key by **Sun 13 Dec 12:00**). Otherwise text only on phones without a Bangla voice, with a clear message (**needs your approval**). |
| D4 | **Verified agricultural officer details** (name, area, official contact, the officer's own consent) | Real officer directory and help requests to real officers (P11) | **Sun 13 Dec 12:00** | Build the full officer flow with **one clearly labelled DEMO officer** in the demo tenant. Real farmers get the verified call-centre number + office guidance. Real officers are added through the invite flow once verified data arrives (**needs your approval**, because it defers onboarding real officers). |
| D5 | **Agriculture call-centre number + hours**, verified from an official source | `tel:` button on the officer card (P7) | Sun 13 Dec 17:30 | Show no number, only "visit your Upazila Agriculture Office" guidance |
| D6 | Upazila list source (official geo codes) | Upazila-level officer assignment (P11) | Sun 13 Dec 12:00 | Division-level assignment (existing `BD-A…H` codes) |
| D7 | **Approval of D-043** (audio leaves our systems; overrides a `CLAUDE.md` rule) | Any audio sent to STT | Sat 12 Dec 21:00 | Browser STT (D1 fallback) still needs D-043, worded for that path |
| D8 | **Owner (Apon) available for deploy**: Supabase SQL Editor, Render env vars, Vercel, merge | P9, P12 | Confirm by **Sun 13 Dec 18:00**; needed Mon 14 Dec 08:00–10:00 and 16:00–18:30 | No good fallback. Phones need HTTPS for the microphone, so a local demo needs a trusted tunnel (owner/you decide). Escalate early. |
| D9 | 3 test phones (low-end Android Chrome, Samsung Internet, iPhone Safari) + 3 speakers for 30 clips | P1, P10, P12 | Sat 12 Dec 20:30 | Minimum 1 Android phone + 15 clips. Lower confidence is recorded as such. |
| D10 | **Free space on drive C:** (currently 0 MB; breaks tooling) | Everything | Sat 12 Dec 19:30 | None; you need to free space (I will not delete your files) |
| D11 | Team agreement: Raisa's role was moved to Salwa in the 10–13 Nov Gantt | Merge in P9 | Sun 13 Dec 18:00 | Raise at stand-up; the PR description explains the scope |
| D12 | Docker running locally (real Postgres + Redis for integration tests) | P2 onward | Sat 12 Dec 20:30 | Unit tests only, plus integration tests in CI after push (lower confidence; recorded) |

### Phase 0 status (checked Sat 12 Dec, 19:30–20:00)

| ID | Status | Note |
|---|---|---|
| D1 | **ANSWERED 13 Dec: Sarvam `saaras:v4`** (Apon's backend on `main`, kept by Raisa, DECISIONS D-052) | The Sarvam key on Render is Apon's (sync plan S5); until then voice runs as text / the phone's own speech recognition |
| D2 | Pending | Checked in P1 |
| D3 | Pending | Checked in P1 on the test phones |
| D4 | **OPEN, needs Raisa** | No verified officer data in the repo. Due Sun 13 Dec 12:00 |
| D5 | Partly found, not yet confirmed | Search results (2018 Ministry of Agriculture presentation; Dhaka district government portal) give **16123**, 9 am–5 pm, closed Fridays, reduced call rate. DAE also lists **Krishak Bandhu Seva 3331** (9 am–5 pm, registered farmers). The official `.gov.bd` pages could not be loaded with certificate checks on, so the number is **not shown in the app** until confirmed. Due Sun 13 Dec 17:30 |
| D6 | Pending | Due Sun 13 Dec 12:00 |
| D7 | **APPROVED 13 Dec by Raisa** | Recorded as D-045 (Apon's numbering) with Sarvam as the provider, approval in DECISIONS D-052 |
| D8 | **OPEN, needs Raisa/Apon** | Confirm by Sun 13 Dec 18:00 |
| D9 | **OPEN, needs Raisa** | Phones and voice-clip speakers |
| D10 | **Resolved** | Drive C: now has 14 GB free |
| D11 | **OPEN, needs Raisa** | Confirm by Sun 13 Dec 18:00 |
| D12 | **Resolved** | Docker Desktop started. Windows reserves port 55432 (Hyper-V range 55374–55473), so the test Postgres runs on **45432** via a local override file kept outside the repo (`D:\Downloads\cg-scratch\test-ports.override.yml`); test env vars point there |

**Branch:** `raisa/voice-agent`, created from the latest `main` (`d2e7826`, which includes 3 new upstream commits: real SMS OTP, Bangla typography).

**Git identity on this machine:** commits are authored as `joe4ffs <priiyahasan510@gmail.com>` (the existing global git config). The config is not changed.

**Baseline before any change:**
- Frontend: 271/271 tests pass. One suite (`src/design/tokens.test.ts`) fails to load because this machine checks files out with CRLF (`core.autocrlf=true`) and the test searches for an LF marker. This is pre-existing and environment-only; it is not caused by this work.
- Backend (full suite on real Postgres + Redis, migrations at head): 844 passed, 1 skipped (`gunicorn.arbiter` needs `fcntl`, unavailable on Windows), 1 failed: `test_login_timing_does_not_reveal_whether_the_account_exists`. That is the flaky 50 ms timing test already noted in `PROGRESS.md`; it passed 3/3 when rerun alone. Pre-existing; not caused by this work.

**Highest deadline risks:** D1, D4, D8. In particular, the officer-to-farmer end-to-end encryption (E2EE) copy (P11) is the most complex item. If P11 starts late, I will ask whether to cut it before cutting anything else.

---

## 3. Schedule overview

| Phase | Name | Start | Finish | Effort | Deliverable |
|---|---|---|---|---|---|
| P0 | Dependencies, access, baseline | Sat 12 Dec 19:30 | 20:30 | 1 h | §2 table resolved; baseline tests green |
| P1 | Spike (STT, formats, TTS) | Sat 12 Dec 20:30 | 22:30 | 2 h | Spike report + go/no-go (M1) |
| P2 | Database migration + consent | Sat 12 Dec 22:30 | 23:59 | 1.5 h | `0005_voice` up/down/up + RLS tests |
| P3 | Pure domain policy + question bank | Sun 13 Dec 08:00 | 10:00 | 2 h | `voice_policy.py` + `clarify_questions.json` |
| P4 | STT service + LLM intent + prompts | Sun 13 Dec 10:00 | 12:30 | 2.5 h | `stt.py`, `intent_v1`, `advice_v2` |
| P5 | Agent orchestration + jobs | Sun 13 Dec 12:30 | 15:30 | 3 h | `voice_agent.py`, `voice_turn` job, purge cron |
| P6 | API, security headers, config | Sun 13 Dec 15:30 | 17:30 | 2 h | `voice.py` endpoints (M2) |
| P7 | Frontend (Ask page, recorder, officer card) | Sun 13 Dec 17:30 | 21:30 | 4 h | `/app/ask` working against the local API |
| P8 | Local end-to-end tests | Sun 13 Dec 21:30 | 23:59 | 2.5 h | Playwright journey green (**M3**) |
| P9 | Hosted deploy of R1 (demo tenant) | Mon 14 Dec 08:00 | 10:00 | 2 h | Public URL works (M4) |
| P10 | Real-phone acceptance, round 1 + fixes | Mon 14 Dec 10:00 | 12:00 | 2 h | Farmer tests A, B, D, E pass |
| P11 | Officer contact (former R2) + server TTS if needed | Mon 14 Dec 12:00 | 16:00 | 4 h | Officer role, help requests, E2EE copy, inbox (M5) |
| P12 | Redeploy + full acceptance, round 2 | Mon 14 Dec 16:00 | 18:30 | 2.5 h | All §5 tests pass on hosted (M6) |
| P13 | Bug fixes, docs, freeze | Mon 14 Dec 18:30 | 21:00 | 2.5 h | Final deploy; docs done (M7) |
| P14 | Final demo + buffer | Mon 14 Dec 21:00 | 23:59 | 1 h + buffer | Demo done (**M8**) |

**Total planned effort:** about 34 h over 2.2 days. Sat 00:00–08:00 and Sun 00:00–08:00 are rest. If a phase overruns, the first buffer is P13; the second is P14's buffer.

---

## 4. Phase checklists

### P0: Dependencies, access, baseline (Sat 12 Dec 19:30–20:30, 1 h)

**Tasks**

- [ ] You free space on drive C: (D10)
- [ ] `git pull`; create branch `raisa/voice-agent`
- [ ] Confirm or obtain the decisions D1–D12 (§2); write the answers into §2
- [ ] Draft **D-043** in `DECISIONS.md`: audio goes to a named STT provider, not stored, separate consent
- [ ] Start the local stack (`make env certs up`) and run the baseline tests (`make test`, `npm test`)
- [ ] Copy this plan to `docs/plans/phase-13-voice.md`

**Verify**

- [ ] `make test` and `npm test` output saved
- [ ] §2 table has an answer or a chosen fallback for every row due today

**Done when**

- [ ] The baseline suite is green (or pre-existing failures are recorded before any change)
- [ ] D1, D7, D9, D10, D12 are answered

---

### P1: Spike (Sat 12 Dec 20:30–22:30, 2 h). Production code is not touched.

**Tasks**

- [ ] Record 30 clips (3 speakers, including field noise) of typical farmer problems in Bangla, with speaker consent
- [ ] Send the clips to the chosen STT (D1) with a throwaway script outside the app; measure latency
- [ ] Two Bangla speakers rate each transcript: "meaning understood: yes / no"
- [ ] On each test phone: which `MediaRecorder` MIME types work (webm/opus, mp4); whether `speechSynthesis.getVoices()` has a Bangla voice
- [ ] One test call: does Meta `muse-spark-1.3` accept audio? (D2)

**Verify**

- [ ] Results table in `docs/plans/phase-13-voice-spike.md`: per clip, the result and latency; per phone, formats and voice

**Done when (go/no-go)**

- [ ] **GO** if ≥ 80% of clips are understood **and** median STT latency ≤ 5 s
- [ ] **NO-GO:** stop, present the D1 fallback to you, and continue only with your choice
- [ ] TTS result recorded. If no Bangla voice exists on a phone, D3 becomes urgent.

**P1 status (Sat 12 Dec, ~21:00): PARTIAL, waiting on real phones and voices.** Full report: `docs/plans/phase-13-voice-spike.md`.

- [x] Desk research:
  - Meta accepts audio (`input_audio`, WAV/MP3) but warns audio on `muse-spark-1.3` is degraded; use `muse-spark-1.2`.
  - Independent Bangla benchmark (Sept 2026): Sarvam `saarika:v2.5` best (6.9% character error rate, about 1 s), then Soniox and Deepgram. Dialect and field noise were not tested there.
- [x] Phone test page `docs/plans/spike/voice-spike.html` (formats, Bangla voices, browser speech recognition, clip recording, rating, 16 kHz WAV export) built and checked in headless Chromium. Recording 60 s ≈ 0.7 MB webm; WAV 30 s ≈ 0.96 MB.
- [x] Meta test script `docs/plans/spike/stt_spike.py` built (standard library only; key from `META_API_KEY`, never printed).
- [x] `.gitignore` blocks voice clips and results under `docs/plans/spike/`.
- [ ] **Needs Raisa:** run the page on an Android phone and record 30 clips (3 speakers).
- [ ] **Needs Raisa/Apon:** the Meta key locally, to run `stt_spike.py` on the same clips.
- [ ] Go/no-go recorded in the spike report §5.

---

### P2: Database migration + consent (Sat 12 Dec 22:30–23:59, 1.5 h)

**Tasks**

- [ ] `backend/alembic/versions/0005_voice.py` + `infra/supabase/0005_voice.sql`: tables `voice_conversations` and `voice_turns`, `UNIQUE(user_id, idempotency_key)`, FORCE RLS following the `scans` pattern (Appendix C)
- [ ] `consents.purpose` CHECK gains `'voice_processing'`
- [ ] `backend/app/core/consent_texts.py`: `voice_processing` text in bn + en as a **new version**
- [ ] Integration tests: RLS (another farmer, demo vs real tenant), uniqueness, cascade on user delete

**Verify**

- [ ] `make migrate` up → down → up on real Postgres
- [ ] `python backend/scripts/check_rls.py`
- [ ] New and old integration tests

**Done when**

- [x] Migrations run cleanly in both directions
- [x] `check_rls.py` passes
- [x] A farmer cannot read another farmer's turns (test green)
- [x] The full suite is still green

**P2 status (Sat 12 Dec, ~22:00): DONE.** Commit `6204627`.

- [x] `backend/alembic/versions/0005_voice.py`: `voice_conversations`, `voice_turns`, FORCE RLS, `voice_processing` consent purpose (design choices recorded in D-044)
- [x] `infra/supabase/0005_voice.sql` generated from the migration. Applied to a 0004 database it gives `0005 (head)` and passes the same tests; a second run is refused.
- [x] `consent_texts.py`: `voice_processing` text in bn + en as its own version `voice-v1`, kept out of the registration list
- [x] Migrations up → down → up pass, including a downgrade with an existing voice consent row
- [x] `check_rls.py`: 0 unprotected tables
- [x] New tests: 27 integration (`tests/integration/test_voice_rls.py`) + 3 unit. Full backend suite: 875 passed, 1 skipped (Windows-only), 0 failed.
- [x] ruff, ruff format, mypy, `check_forbidden`, `check_layers`, `check_honesty` all pass

---

### P3: Pure domain policy + question bank (Sun 13 Dec 08:00–10:00, 2 h)

**Tasks**

- [ ] `backend/app/domain/voice_policy.py` (no DB/network/clock):
  - `next_action(state)` → `ask | advise | not_sure | escalate | out_of_scope`
  - `scrub(text)` removes phone numbers (Bangla and Latin digits) and name patterns
  - risk keywords (poisoning, dose, whole field, asks for a human)
  - clarify budget: at most 2 questions
- [ ] `backend/app/data/clarify_questions.json`: question + 2–3 answer options per confusable disease pair, in bn + en, labelled "team-authored, not expert-reviewed". **You review the Bangla wording.**
- [ ] Unit tests: every branch, invalid input, unknown question ids, budget exhaustion

**Verify**

- [ ] `pytest backend/tests/unit/test_voice_policy.py` with branch coverage
- [ ] `check_layers.py` and `check_forbidden.py`

**Done when**

- [x] 100% branch coverage on `voice_policy.py`
- [x] Layer checks pass
- [ ] You have approved the question-bank wording (or flagged lines are fixed). **Waiting on Raisa.**

**P3 status (Sat 12 Dec, ~23:30): DONE except the Bangla wording review.**

- [x] `backend/app/domain/voice_policy.py` (pure): `risk_reason`, `asks_for_human`, `scrub`, `parse_bank`, `make_state`, `pick_question`, `next_action`
- [x] `backend/app/data/clarify_questions.json`: 5 questions; every option restates a BRRI sign from `vision_v2.md`; together they cover all 9 knowledge-base diseases; each has a "জানি না" *("I don't know")* option
- [x] Risk words only match whole words where needed: "বিষয়" *("topic")* does not trigger "বিষ" *("poison")*. Unicode NFC/NFD forms are handled.
- [x] Scrubbing masks phone numbers in Bangla digits, Latin digits, or 7+ spoken digit words, plus e-mails and self-introduced names. Doses such as "৫ কেজি" *("5 kg")* are kept.
- [x] `area_alerts` added to the allowed `voice_turns.action` values in migration 0005 (not yet applied anywhere; Supabase SQL regenerated). A test keeps the DB list and the policy list identical (D-045).
- [x] Tests: 73 unit tests (`tests/unit/test_voice_policy.py`), including property tests (Hypothesis) that the policy never raises and never asks beyond the budget. **100% statement and branch coverage.** Two planted bugs were both caught.
- [x] Full backend suite: 954 passed, 1 skipped (Windows-only), 1 failed: `test_staff_forced_totp_setup_replay_and_recovery`, which passed 3/3 when rerun alone. No authentication code changed, so this is a pre-existing time-based flaky test.
- [x] ruff, ruff format, mypy, `check_layers`, `check_forbidden`, `check_honesty`, `check_rls` all pass

---

### P4: STT service + LLM intent + prompts (Sun 13 Dec 10:00–12:30, 2.5 h)

**Tasks**

- [x] `backend/app/services/stt.py` → `SttService`, built on:
  - `AllowListedClient`
  - circuit breaker
  - 1 retry on timeout/429/5xx
  - daily cap in Redis that fails closed
  - (or the browser-STT path from D1, where the client sends text plus `stt=browser`)
- [x] `backend/app/services/llm.py`: `intent()` method
- [x] `backend/app/ai/prompts/intent_v1.md`. The name must have no inner underscore: `prompt()` validates `[a-z]+_v\d+`.
- [x] `backend/app/ai/prompts/advice_v2.md`: the scrubbed farmer question goes inside `<farmer_question>` as data
- [x] `backend/app/core/config.py`: the new settings (Appendix C); production refuses to start if `VOICE_MODE=live` without a key
- [x] Unit tests with fake HTTP: timeout, 429, 5xx, cap reached, Redis down, non-allow-listed host, an intent `question_id` outside the allowed list

**Verify**

- [x] `pytest backend/tests/unit/test_stt_service.py test_llm_intent.py test_config.py`

**Done when**

- [x] All failure-mode tests pass
- [x] The config test proves the fail-closed start

**P4 status (Sat 12 Dec): DONE.** D-043 approved by Raisa; provider Meta `muse-spark-1.2` (D1).

- [x] `backend/app/domain/audio.py` (pure): checks the WAV header itself. Only mono 16-bit PCM, 8–48 kHz, 0.3 s up to `VOICE_MAX_SECONDS` (30 s), at most `VOICE_MAX_AUDIO_KB` (1 MB). Renamed MP3/WebM, float WAV, stereo and cut-off files are refused with a short reason code **before** any network call or budget spend. The phone converts to 16 kHz WAV (P7).
- [x] `backend/app/services/stt.py` → `SttService.transcribe()`: Meta chat completions with an `input_audio` WAV part, `AllowListedClient` + breaker, 1 retry on timeout/429/5xx, its own daily cap `cg:stt_calls:<date>` that fails closed (no Redis, Redis error, cap 0). Empty or fenced replies become `empty_transcript`, not an empty question. A `bangla_ratio` (share of Bengali letters) is returned so P5 can treat a non-Bangla transcript as misheard. Logs carry only model, latency, seconds, empty, ratio and a reason code; a test proves the transcript and key never appear.
- [x] `backend/app/services/llm.py`: the retry loop is now a shared `post_chat()` (no behaviour change; old tests green); `intent()` (prompt `intent_v1`, farmer words inside `<farmer_words>` as data, angle brackets removed, 1000-char cap); `advice(..., question=)` switches to `advice_v2` with `<farmer_question>`. Without a question, advice is unchanged (`advice_v1`).
- [x] `backend/app/core/config.py`: `VOICE_MODE` (`off` default / `text_only` / `live`), `STT_*`, `VOICE_MAX_SECONDS`, `VOICE_MAX_AUDIO_KB`, `VOICE_RETENTION_DAYS`, all bounded. Production refuses to start with `VOICE_MODE=live` and no key, a disabled provider, or a non-https `STT_BASE_URL`.
- [x] The LLM's suggested `question_id` is never used: the policy picks questions from the bank only (P3). P5 adds an orchestrator test that an out-of-list id has no effect.
- [x] Tests: `test_audio.py`, `test_stt_service.py`, `test_llm_intent.py`, voice cases in `test_config.py`. `audio.py` and `stt.py`: 100% statement and branch coverage. Full backend suite: 1028 passed, 1 skipped (Windows-only), 0 failed.
- [x] ruff, ruff format, mypy (project config; plus strict on the 4 changed modules), `check_layers`, `check_forbidden`, `check_honesty`, `check_rls` all pass
- [ ] Real Bangla clips through Meta: still waiting on the P1 phone test and a local key

---

### P5: Agent orchestration + jobs (Sun 13 Dec 12:30–15:30, 3 h)

**Tasks**

- [x] `backend/app/services/scans.py`: extract the diagnosis step into a reusable method (no behaviour change; existing tests stay green)
- [x] `backend/app/services/voice_agent.py`, the pipeline from Appendix C:
  - STT → scrub → (photo: `ScanService`) → intent → `next_action` → `kb_search` → advice → `advice_validator` → static card fallback
- [x] Transcript stored encrypted (`transcript_enc`), reusing the helper behind `push_subscriptions.endpoint_enc`
- [x] `backend/app/jobs/worker.py`:
  - `voice_turn` job with `job_id = turn_id`
  - daily `purge_voice` cron (deletes rows older than `VOICE_RETENTION_DAYS`)
- [x] Service tests with fake STT/LLM:
  - clarify path
  - advise path
  - 2× not_sure → escalate
  - validator failure → static card
  - prompt injection (RT1–RT8 from `tests/security/red_team_cases.md`)
  - non-rice → out_of_scope

**Verify**

- [x] `pytest backend/tests/unit/test_voice_agent.py backend/tests/integration/test_voice_jobs.py`
- [x] The full suite

**Done when**

- [x] Every path above is tested and green
- [x] Purge deletes only expired rows
- [x] Existing scan tests are unchanged and green

**P5 status (Sat 12 Dec): DONE.** Design choices in D-046.

- [x] `backend/app/services/scans.py`: `diagnose()` extracted from `create()`; `make_advice(disease, question=None)` re-ranks with the farmer's words and uses `advice_v2` only when there is a question. All existing scan tests unchanged and green.
- [x] `backend/app/services/voice_agent.py` → `VoiceAgent`:
  - request half `submit_turn`: input checks → voice consent for audio **and** browser speech (403 otherwise, before any audio moves) → STT in memory → Bangla check (`not_understood` below 50% Bengali letters) → scrub → encrypt (`security.encrypt`, purpose `voice_transcript`) → `queued` row. Only scrubbed text is ever stored or shown to the LLM.
  - job half `process_turn`: claim `queued → processing` once → photo result (the conversation's scan on the first turn, or the turn's own scan) → intent (skipped for button answers, risk words and "talk to a person") → `next_action` → advice / bank question / approved alerts → `done`. Any unexpected error marks the turn `failed / internal`; it never raises to arq.
  - a button answer always answers the conversation's most recent question
  - `create_conversation` (own scan only), `get_turn` (RLS: other farmers get 404), `purge`
- [x] `backend/app/jobs/worker.py`: `voice_turn` (job id `voice_turn:<turn id>`, `max_tries=1`), daily `purge_voice` at 03:00 Dhaka behind the cron lock; `enqueue_voice_turn` sends only the id. The in-process worker shares the API's services; the separate worker container builds its own.
- [x] `purge` deletes expired conversations (turns cascade) and marks turns stuck in `queued`/`processing` for 10+ minutes as `failed / stuck`, so the phone stops polling.
- [x] Migration `0006_voice_area_alerts.py` + `infra/supabase/0006_voice_area_alerts.sql`: `main` already has `0005` (PR #57), so the P3 `area_alerts` change moved out of `0005` into its own migration. Up, down (with an `area_alerts` row) and up pass; the SQL file works once on a 0005 database and is refused on a second run. P11's officer migration becomes `0007`.
- [x] `core/authz.py`: `voice:use` (farmers only, no staff).
- [x] Tests: 35 unit (`tests/unit/test_voice_agent.py`) + 22 integration (`tests/integration/test_voice_jobs.py`): clarify, advise (photo / answer / words), healthy, 2× not_sure → escalate, LLM down, validator failure → static card, non-rice → out_of_scope, out-of-list question id ignored, area alerts (approved + own division + own tenant only), RT1–RT8, consent, STT failures store nothing, cross-farmer access, staff refused, expiry, purge, worker functions. `voice_agent.py` 96% branch coverage (uncovered: the concurrent-duplicate race path copied from `scans.py`). Three planted bugs were all caught.
- [x] Full backend suite: 1085 passed, 1 skipped (Windows-only), 0 failed. ruff, ruff format, mypy (project config; strict on `voice_agent.py`), `check_layers`, `check_forbidden`, `check_honesty`, `check_rls` all pass.
- [ ] RT4 needs a reviewed emergency line in `bn.json` (P7). The emergency number must be sourced first, like D5. The backend returns reason `health_emergency`.

---

### P6: API, security headers, config (Sun 13 Dec 15:30–17:30, 2 h) → **M2**

**Tasks**

- [x] `backend/app/api/v1/voice.py`: all endpoints in Appendix C, including `GET /api/v1/help/contacts`
- [x] Register the router in `api/v1/__init__.py`
- [x] `core/authz.py`: farmer-only policies; update `tests/security/authz_matrix.yaml`
- [x] Rate limit per user (`core/ratelimit.py`)
- [x] Upload checks: MIME + magic bytes, ≤ 60 s, ≤ 1 MB
- [x] Idempotency on turn creation
- [x] Consent check: audio without `voice_processing` consent → 403
- [x] `microphone=()` → `microphone=(self)` in:
  - `backend/app/core/middleware.py:37`
  - `infra/nginx/security-headers.conf:8`
  - `frontend/vercel.json:27`
  - plus `backend/tests/api/test_health_and_headers.py`
- [x] `infra/render.yaml`: new env vars (`sync: false`); add the STT host to `OUTBOUND_ALLOWLIST`

**Verify**

- [x] API tests:
  - 10 parallel requests with the same key → 1 turn
  - no consent → 403
  - `VOICE_MODE=off` → 404/503
  - oversize or wrong-type upload → 413/415
- [x] Authz matrix
- [x] Schemathesis (zero 5xx)
- [x] Header tests

**Done when**

- [x] All of the above are green
- [x] **M2 reached**

**P6 status (Sat 12 Dec): DONE. M2 reached** (backend complete, tests green). Design choices in D-047.

- [x] `backend/app/api/v1/voice.py`: `GET /voice/config`, `GET|PUT /voice/consent`, `POST /voice/conversations`, `GET|DELETE /voice/conversations/{id}`, `POST /voice/turns`, `GET /voice/turns/{id}`, `GET /help/contacts`. Registered in `main.py`.
- [x] The turn upload is `POST /api/v1/voice/turns` with `conversation_id` as a form field (Appendix C had `/conversations/{id}/turns`), so its body-size override stays exact-path. A photo goes through the existing `POST /scans` and is linked by `scan_id`; a photo alone is a valid turn.
- [x] Upload checks at the edge: declared type must be WAV and the bytes must start `RIFF…WAVE` (415 otherwise), size over `VOICE_MAX_AUDIO_KB` → 413, and the middleware cuts bodies over limit + 64 KB. `domain/audio.py` then checks the full header.
- [x] Rate limits: `voice_turn` 10/min and 120/day per user; `voice_conversation` 30/hour.
- [x] Voice consent: `GET|PUT /voice/consent` uses its own text version `voice-v1`, audit-logged like other consents. Without it, audio and browser speech get 403 before the audio goes anywhere.
- [x] Kill switch: `VOICE_MODE=off` → every voice route except `/voice/config` answers 404. `text_only` → audio answers 503 `stt_unavailable`; typing works.
- [x] The queue gets only the turn id. With `JOBS_MODE=off` or Redis down, the turn is answered inside the request instead of being left queued.
- [x] `GET /help/contacts` returns only numbers marked `verified` in `backend/app/data/help_contacts.json`. 16123 and 3331 are listed as unverified (D5), so today it returns office guidance only.
- [x] `microphone=(self)` in `core/middleware.py`, `infra/nginx/security-headers.conf`, `frontend/vercel.json`; a test checks that all three agree.
- [x] `infra/render.yaml`: `VOICE_MODE=off`, `STT_PROVIDER=meta`, `STT_BASE_URL`, `STT_MODEL=muse-spark-1.2`, `STT_API_KEY` (sync: false; empty = use `LLAMA_API_KEY`), `STT_DAILY_CALL_CAP=300`, `VOICE_RETENTION_DAYS=30`. `api.meta.ai` was already in `OUTBOUND_ALLOWLIST`.
- [x] Tests: 15 API tests (`tests/api/test_voice_api.py`, real Postgres + Redis + in-process worker, fake STT/LLM), authz matrix +9 routes × 7 principals (the matrix app runs with `VOICE_MODE=text_only`), 10 parallel submits with one key → 1 turn and 1 enqueue (`tests/integration/test_voice_jobs.py`), 2 header tests. Schemathesis: zero 5xx.
- [x] Full backend suite: 1174 passed, 1 skipped (Windows-only), 1 failed: `test_login_timing_does_not_reveal_whether_the_account_exists`, which passed 3/3 alone (the known timing flake from P0; no login code changed). ruff, ruff format, mypy, `check_layers`, `check_forbidden`, `check_honesty`, `check_rls`, `check_i18n` all pass.

---

### P7: Frontend (Sun 13 Dec 17:30–21:30, 4 h)

**Tasks**

- [x] Lazy routes `/app/ask`, `/app/ask/:id` → `frontend/src/app/pages/voice.tsx` (separate chunk)
- [x] `frontend/src/features/voice/recorder.ts`: `MediaRecorder`, MIME detection from the P1 results, 60 s timer
- [x] `frontend/src/features/voice/api.ts`: create turn, poll every 2 s, stop on done/failed
- [x] Consent screen; microphone-denied path (text box + answer buttons)
- [x] Transcript confirmation ("আপনি বলেছেন…" *"You said…"*)
- [x] Clarifying question as buttons + mic
- [x] Advice card reusing the scan result's advice rendering + `useSpeech()` read-aloud
- [x] `frontend/src/lib/outbox.ts`: voice item type; resend with the same Idempotency-Key
- [x] `OfficerHelpCard`:
  - `tel:` button (only if D5 is verified)
  - office guidance
  - "সারাংশ শেয়ার করুন" *("Share summary")*: preview first, then the Web Share API
- [x] Entry buttons in `frontend/src/app/pages/farmer.tsx`: home + result page
- [x] All strings in `frontend/src/i18n/bn.json` first, then `en.json`
- [x] "Delete all" in the conversation view

**Verify**

- [x] `npm test` (component tests for every state: recording, sending, queued, polling, question, advice, error, mic denied)
- [x] `npm run lint`, typecheck, `check_i18n.py`
- [x] Bundle budget (`check-budgets.mjs`)
- [x] axe

**Done when**

- [x] All green
- [x] Farmer bundle ≤ 170 KB
- [x] axe shows 0 serious/critical issues
- [x] A manual run in desktop Chrome against the local API works

**P7 status (Sat 12 Dec): DONE.** Design choices in D-048.

- [x] Route `/app/ask/:id?` → `frontend/src/app/pages/voice.tsx`, its own chunk (59.3 KB of the 120 KB route budget). One route with an optional id, and the page transition keys all `/app/ask/…` paths alike, so the page stays mounted when a new conversation gets its id (otherwise the turn being polled was lost).
- [x] `features/voice/recorder.ts`: `MediaRecorder` (webm/opus or mp4, whatever the phone has), then decode + resample to 16 kHz mono WAV on the phone (`features/voice/wav.ts`), stops itself at `max_seconds` from the server. Errors map to denied / no device / unsupported / too short.
- [x] `features/voice/browserStt.ts`: Chrome speech recognition (bn-BD) only when the server has no STT (`text_only`); needs the same consent; sent as `stt=browser`.
- [x] `features/voice/api.ts`: config, consent, conversations, turns, help; `useTurnPoll` polls every 2 s and stops on done/failed.
- [x] Consent sheet shows the server's `voice-v1` text; "I agree" starts the recording straight away, "Not now" moves focus to the text box. Mic denied / unsupported → plain message + text box.
- [x] "আপনি বলেছেন / লিখেছেন / আপনার উত্তর" for each turn, plus "ভুল শুনেছে? আবার বলুন" after audio.
- [x] Bank question as big option buttons (and the mic stays available); advice reuses the scan result's advice card, sources and read-aloud, moved to `features/scans/AdviceViews.tsx` (scan page unchanged).
- [x] Not sure, escalate (risk reason in plain words; `health_emergency` says "go to the nearest hospital now" with **no number**), out of scope, area alerts, failed turn: each its own card.
- [x] `OfficerHelpCard`: `tel:` buttons only for numbers the server marks verified (none yet, D5); office guidance; "সারাংশ শেয়ার করুন" opens a preview first (disease + advice steps only, never the farmer's words or phone), then the Web Share API or copy.
- [x] Offline: the turn waits in a separate IndexedDB store (`cg-voice-outbox`, same Idempotency-Key, max 20), sent when back online; "Delete all" clears it too.
- [x] Entry buttons: farmer home ("কথা বলে প্রশ্ন করুন") and the scan result ("এই ফলাফল নিয়ে প্রশ্ন করুন" → `/app/ask?scan=<id>`).
- [x] 88 new strings in `bn.json` first, then `en.json`; Bangla numerals for seconds/days/counts. `check_i18n`: 556 keys, identical.
- [x] Backend: the turn view now includes `answer_option_id` (the farmer's own choice), so the page can show "your answer".
- [x] Tests: `voice.test.tsx` 13 page tests (typed → question → answer → advice; polling; consent; recording; mic denied; no mic; STT unavailable; escalation + share preview; verified number → call button; offline; voice off; delete all; failed turn), 3 with axe (0 violations), plus `wav.test.ts` and `recorder.test.ts` (11). Full frontend suite 295/295 with 2 workers; with all workers the shared machine (other apps running) makes timing tests in `auth`/`guards`/`voice` fail at random, and they pass when rerun. `tokens.test.ts` still fails on the CRLF checkout (known since P0).
- [x] `eslint --max-warnings 0`, typecheck, build, CSP check, budgets: initial JS 161.2 / 170 KB.
- [x] Manual run (headless Chromium 360×740 against the local API + test DB, `VOICE_MODE=text_only`): sign-in, home entry, consent sheet, typed question → not sure, risk words → escalation with office guidance and no phone link, share preview without the farmer's words, delete all → home. Only console message: an existing React prop warning from the landing page.
- [ ] Real phone with a real microphone and Meta STT: P10 (needs the key and phones).

---

### P8: Local end-to-end tests (Sun 13 Dec 21:30–23:59, 2.5 h) → **M3**

**Tasks**

- [x] Playwright journeys at 360 px, in `bn` and `en`. Chromium runs with `--use-fake-device-for-media-stream --use-file-for-fake-audio-capture=<clip>`; STT is stubbed in the test environment.
  1. Speech + photo → clarifying question → button answer → advice with citations
  2. Text only, no photo
  3. Offline send → reload → online → exactly one turn
  4. Microphone denied → text path
  5. Escalation → officer card
- [x] CSP: zero violations with the production header injected

**Verify**

- [x] `npx playwright test e2e/journeys/voice*.spec.ts`
- [x] The full backend and frontend suites
- [x] `/security-review` on the diff so far

**Done when**

- [x] All journeys are green on the local stack. **M3: working end-to-end flow by 13 Dec.**
- [x] Commit; `PROGRESS.md` line added

---

### P9: Hosted deploy of R1, demo tenant (Mon 14 Dec 08:00–10:00, 2 h) → **M4**

**Tasks** (needs the owner, D8)

- [ ] Push `raisa/voice-agent`; open a PR with the scope + D-043; CI green; owner merges
- [ ] Owner runs `infra/supabase/0005_voice.sql`, then `infra/supabase/0006_voice_area_alerts.sql`, in the Supabase SQL Editor; I verify read-only (tables, RLS, policies, the `area_alerts` action)
- [ ] Render env vars: `VOICE_MODE=live` (demo tenant first), STT key, caps
- [ ] Vercel: new `Permissions-Policy` header deployed
- [ ] Smoke test: `/health`, then the demo farmer journey from a laptop

**Verify**

- [ ] Hosted `/health/ready` OK
- [ ] Response headers show `microphone=(self)`
- [ ] Supabase advisor shows no new warnings

**Done when**

- [ ] The demo farmer completes the full voice journey on the public URL from a real phone. **M4.**

---

### P10: Real-phone acceptance, round 1 + fixes (Mon 14 Dec 10:00–12:00, 2 h)

**Tasks**

- [ ] Run §5 tests **A, B, D, E** on the 3 phones; log the results in `docs/testing/voice-acceptance.md`
- [ ] Fix every failure, redeploy, rerun the failed test

**Done when**

- [ ] A, B, D, E pass on at least the Android phone and one other phone
- [ ] Remaining issues are logged with a severity

---

### P11: Officer contact, former R2 scope (Mon 14 Dec 12:00–16:00, 4 h) → **M5**

Scope depends on D4/D6. Real officers only if verified; otherwise **one labelled DEMO officer, if you approve**.

**Tasks**

- [ ] Migration `0007_officer_help.py` + `infra/supabase/0007_officer_help.sql` (0006 is taken by the `area_alerts` action, D-046):
  - roles `OFFICER` / `DEMO_OFFICER`
  - `officer_keys` (public key JWK, fingerprint, `verified_by`, `verified_at`)
  - `help_requests` (farmer, officer, region/upazila, status `sent|seen|closed`, ciphertext, ephemeral public key, `expires_at`)
  - FORCE RLS: the farmer sees own requests; the officer sees assigned requests
- [ ] Officer onboarding through the existing invite flow (`invites` + 2FA). The officer's phone generates an ECDH key pair (WebCrypto, private key non-extractable in IndexedDB); the admin verifies the fingerprint.
- [ ] Assignment rule: the officer responsible for the farmer's chosen upazila (or division if D6 falls back). **Not** GPS distance.
- [ ] Farmer "কর্মকর্তার কাছে পাঠান" *("Send to officer")*:
  - consent screen listing exactly what is sent (summary, optional photo, optional phone number)
  - encrypted in the browser (ephemeral ECDH + HKDF + AES-GCM)
  - server stores ciphertext only
- [ ] Officer inbox (staff bundle): decrypt on device, mark "seen"; the farmer sees the status "কর্মকর্তা দেখেছেন" *("The officer has seen it")*
- [ ] Endpoints:
  - `POST /api/v1/help/requests`
  - `GET /api/v1/help/requests`
  - `GET /api/v1/officer/requests`
  - `POST /api/v1/officer/requests/{id}/seen`
  - `POST /api/v1/officer/keys`
- [ ] **If D3 requires it:** `services/tts.py` + `GET /api/v1/voice/turns/{id}/audio`; env `TTS_PROVIDER`, `TTS_API_KEY`
- [ ] Tests:
  - RLS (another officer cannot read)
  - the server never sees plaintext (assert the stored bytes ≠ plaintext)
  - a wrong key fails decryption
  - consent missing → 403
  - authz matrix

**Done when**

- [ ] Test C (§5) passes locally
- [ ] All tests green. **M5.**

**Risk:** this is the most complex phase. If it has not started by 13:00, I will ask you whether to drop the E2EE copy (keeping the call-centre and share flow).

---

### P12: Redeploy + full acceptance, round 2 (Mon 14 Dec 16:00–18:30, 2.5 h) → **M6**

**Tasks**

- [ ] Owner merges and applies `0007` SQL; deploy
- [ ] Run **all** §5 tests (A–F) on real phones against the hosted URL

**Done when**

- [ ] Every §5 checkbox is ticked, or a failure is fixed and retested. **M6.**

---

### P13: Bug fixes, docs, freeze (Mon 14 Dec 18:30–21:00, 2.5 h) → **M7**

**Tasks**

- [ ] Fix the remaining issues
- [ ] `docs/security/privacy.md`: data table + retention (Appendix D)
- [ ] Trust Centre honesty text: "not end-to-end encrypted for AI processing"
- [ ] `docs/research/sources.md`: call-centre number with access date
- [ ] `DECISIONS.md`: D-043 (+ officer decisions)
- [ ] `PROGRESS.md`
- [ ] `/security-review` on the full diff
- [ ] `check_honesty.py`
- [ ] Final deploy at 21:00 (freeze)

**Done when**

- [ ] The honesty check passes
- [ ] The security review has no open high/medium findings
- [ ] The final deploy is smoke-tested. **M7.**

---

### P14: Final demo + buffer (Mon 14 Dec 21:00–23:59) → **M8**

- [ ] Run the end-to-end demo on a real phone over mobile data: test A, then test C
- [ ] Record it
- [ ] Buffer for emergency fixes until 23:59 (fix → retest → redeploy only)

---

## 5. Final acceptance tests

All tests run on **real phones**, against the **hosted** URL, signed in as the demo farmer, unless stated otherwise. Each result (pass/fail, phone, time) goes in `docs/testing/voice-acceptance.md`.

### Test A: Farmer describes a problem by voice, with a photo and a follow-up

- [ ] From home, tap "কথা বলে সাহায্য নিন" *("Get help by talking")*
- [ ] The first-time consent screen appears in Bangla; it can be read aloud; tap "রাজি আছি" *("I agree")*
- [ ] The browser asks for microphone permission; allow it
- [ ] Say in Bangla: "ধানের পাতায় বাদামি বাদামি দাগ, চার পাঁচ দিনে বাড়তেছে।" *("Brown spots on the rice leaves, spreading over four or five days.")*
- [ ] Attach a leaf photo; tap "পাঠান" *("Send")*
- [ ] Progress steps are visible
- [ ] "আপনি বলেছেন: …" *("You said: …")* shows a transcript whose meaning matches
- [ ] A follow-up question is shown **and** read aloud; tapping an answer button works
- [ ] Advice is shown with:
  - a BRRI citation under each step
  - the safety line
  - "কৃষিবিদ এখনো যাচাই করেননি" *("Not yet reviewed by an agronomist")*
  - no chemical names
- [ ] The advice is read aloud in Bangla ("আবার শুনুন" *"Listen again"* works)
- [ ] "উত্তর পাওয়া গেছে" *("Answer received")* is shown; the conversation appears in History
- [ ] Total time ≤ 45 s on mobile data (excluding a cold start)

### Test B: Without a photo, and by text

- [ ] Start a conversation by voice without a photo → a sensible question or advice arrives
- [ ] Start a conversation by typing only → the same outcome

### Test C: Officer contact, verifying exactly how the farmer reaches help

1. **Trigger**
   - [ ] Say "আমি মানুষের সাথে কথা বলতে চাই" *("I want to talk to a person")*, **or** cause 2× "not sure" (an unclear photo twice)
   - [ ] The officer-help card appears
2. **Call**
   - [ ] Tap the call button → the phone's **own dialler** opens with the **verified call-centre number** (the D5 number exactly)
   - [ ] If D5 is unverified, **no** number is shown, only office guidance
3. **Share**
   - [ ] Tap "সারাংশ শেয়ার করুন" *("Share summary")* → a preview shows exactly what will be shared
   - [ ] Confirm → the phone's share sheet opens; the server sends nothing (verified in the network log)
4. **Send to officer** (P11)
   - [ ] Tap "কর্মকর্তার কাছে পাঠান" *("Send to officer")*
   - [ ] The consent screen lists the summary, photo and phone number, each optional
   - [ ] Confirm → status "পাঠানো হয়েছে" *("Sent")*
   - [ ] The officer for the farmer's area (DEMO officer if D4 falls back, clearly labelled) sees and decrypts the request on their own phone
   - [ ] The farmer's status changes to "কর্মকর্তা দেখেছেন" *("The officer has seen it")*
   - [ ] Another officer **cannot** see the request
   - [ ] A DB row shows ciphertext only

### Test D: Weak connectivity

- [ ] Record, enable airplane mode, tap send → "নেট নেই, ফোনে রাখা হলো" *("No network; saved on the phone")* and a queued count
- [ ] Reload the app while offline → the item is still queued
- [ ] Disable airplane mode → it sends automatically; **exactly one** entry in History (no duplicate)
- [ ] Disconnect during polling → reconnect → the answer appears
- [ ] On a throttled hotspot (slow 3G), the journey completes; the cold-start message appears if the server was asleep

### Test E: Microphone permission denied

- [ ] Deny the microphone → "মাইক বন্ধ আছে। লিখে প্রশ্ন করুন।" *("The mic is off. Please type your question.")*
- [ ] The text box and answer buttons work; advice arrives
- [ ] Decline voice consent → the same text path, and no audio is ever uploaded (network log)

### Test F: Privacy protections

- [ ] No audio stored: no audio column exists; no bucket objects; the `voice_turns.has_audio` flag only
- [ ] No photo stored: only `image_sha256`
- [ ] The transcript in the DB is encrypted (`transcript_enc` is not readable plaintext)
- [ ] Phone numbers spoken in a question do not reach the LLM (scrub test + request log in the test environment)
- [ ] Render logs contain no transcript, phone number or audio (grep over the test-session logs)
- [ ] "Delete all" → the SQL check shows no rows for that conversation
- [ ] Purge: a row backdated 31 days is deleted by `purge_voice` (staging)
- [ ] Another farmer's account cannot open the conversation URL (404)
- [ ] Withdrawing voice consent → the next audio upload is refused (403) and the text path still works
- [ ] The Trust Centre and consent text do not claim end-to-end encryption for AI processing
- [ ] Response headers: `microphone=(self)`; CSP unchanged (`connect-src 'self'`)

---

## 6. Deliverable-to-phase map

**Every deliverable from the previous plan, including former R2 items.**

| Deliverable | Phase |
|---|---|
| D-043 decision; external dependency checks | P0 |
| Copy plan to `docs/plans/phase-13-voice.md` | P0 |
| Spike: STT quality/latency, recorder formats, Bangla TTS voices, Meta audio check | P1 |
| **Speech-to-text converter** (`SttService`, browser fallback; see Appendix C, "Speech-to-text (STT) converter") | P4 (built), P5–P8 (wired, tested) |
| Migration `0005_voice` + Supabase SQL, RLS, `voice_processing` consent + texts | P2 |
| `domain/voice_policy.py`, `data/clarify_questions.json` | P3 |
| `services/stt.py`, `llm.intent()`, `intent_v1.md`, `advice_v2.md`, config settings | P4 |
| `scans.py` refactor, `services/voice_agent.py`, `transcript_enc`, `voice_turn` job, `purge_voice` cron | P5 |
| `api/v1/voice.py` (all endpoints incl. `help/contacts`), authz + matrix, rate limit, idempotency, upload checks | P6 |
| Permissions-Policy change ×3 + header tests; `render.yaml` env vars; outbound allow-list | P6 |
| Frontend routes, recorder, API client, outbox, consent, transcript confirm, question buttons, advice + read-aloud, officer card (call + share), entry buttons, i18n, delete all | P7 |
| Unit / integration / E2E test plans | P2–P8 (unit/integration per phase; E2E in P8) |
| `/security-review` | P8, P13 |
| Hosted deploy (Supabase SQL, Render env, Vercel headers, kill switch) | P9, P12 |
| Mobile acceptance checklist | P10, P12 |
| **Former R2:** verified officers via invite + 2FA, `OFFICER` role | P11 |
| **Former R2:** consent-based help requests, E2EE officer copy, officer inbox | P11 |
| **Former R2:** server-side TTS (conditional on D3) | P11 |
| **Former R2:** pilot-upazila real officers (conditional on D4) | P11 (DEMO officer if D4 is unavailable, with your approval) |
| `privacy.md`, Trust Centre text, `sources.md`, `DECISIONS.md`, `PROGRESS.md` | P13 |
| Final demo | P14 |

---

## Appendix A: Decision and rationale

### Decision

- **Primary: Option 1, the Bangla AI Voice Agent.** Voice is optional; the same agent also works with typed questions and tap-to-answer buttons.
- **Option 2, officer contact,** ships as the escalation path: call centre + share in P7, and full officer requests in P11.

### Why Option 1 first

About 70% of what it needs already exists in the repo:

| Already exists | Where |
|---|---|
| Diagnosis from a photo, with "not sure" when uncertain | `services/scans.py`, `domain/decision.py`, `ai/prompts/vision_v2.md` |
| Bangla advice with BRRI citations, validator, static fallback card | `domain/kb_search.py`, `domain/advice_validator.py`, `data/kb_brri_rice.json` |
| Safe LLM client (allow-list, timeout, retry, breaker, daily Redis cap) | `services/llm.py` |
| Read-aloud of advice (`speechSynthesis`) | `useSpeech()` in `pages/farmer.tsx` |
| Offline outbox + Idempotency-Key | `lib/outbox.ts`, `newIdempotencyKey` |
| Farmer login, sessions, consents table, RLS, demo tenant | `0002_identity.py`, `core/consent_texts.py` |
| In-process background jobs | `jobs/worker.py` (arq) |

### Why Option 2 is not primary

- No verified officer data is in the repo, and no source is confirmed (D4).
- Officers' personal numbers must not be shown without their consent.
- A live demo cannot show a real officer, and a fake one would break the honesty rule (a DEMO officer must be labelled).
- The existing `REVIEWER` role is not an agriculture officer.

### What "nearest officer" means

- **Rule: administrative responsibility, not geographic distance.**
- DAE assigns an SAAO per union block and an Upazila Agriculture Officer per upazila.
- The closest officer by GPS may not be responsible for the farmer.
- GPS is sensitive and currently blocked (`geolocation=()`).
- The farmer chooses their division (`BD-A…H`) and upazila (D6).

### Rule conflict

- `CLAUDE.md`: *"LLM never receives personal data or images. Images never leave our systems."*
- D-031 already changed the rule for images.
- Voice is personal data, so it needs **D-043** plus a separate consent (D7).

### Scope

Rice only. Non-rice photos get the existing `notRice` message + the officer card.

---

## Appendix B: Farmer user journey

**Example: Karim Mia, Rangpur, Aman season, sees brown spots on rice leaves.**

1. **Start**
   - Home `/app`: "কথা বলে সাহায্য নিন" *("Get help by talking")*
   - Or the result page `/app/scan/:id`: "এই বিষয়ে প্রশ্ন করুন" *("Ask about this")*, which carries the scan context
2. **Consent** (first time, with read-aloud):
   - "আপনার কথা লেখায় বদলাতে একটি বাইরের সেবায় যাবে। অডিও আমরা রাখি না। লেখাটা ৩০ দিন পরে মুছে যায়।" *("Your voice will go to an outside service to be turned into text. We do not keep the audio. The text is deleted after 30 days.")*
   - Buttons: "রাজি আছি" *("I agree")* / "না, লিখে প্রশ্ন করব" *("No, I'll type my question")*
3. **Microphone permission:** the browser prompt. If refused, the text box and buttons remain.
4. **Speak** (≤ 60 s):
   - "ধানের পাতায় বাদামি বাদামি দাগ, চার পাঁচ দিনে বাড়তেছে।" *("Brown spots on the rice leaves, spreading over four or five days.")*
   - Optional "ছবি যোগ করুন" *("Add photo")*, then "পাঠান" *("Send")*
5. **Wait:**
   - "শুনছি…" *("Listening…")* → "ছবি দেখছি…" *("Looking at the photo…")* → "উত্তর তৈরি হচ্ছে…" *("Preparing the answer…")*
   - Offline: "নেট নেই, ফোনে রাখা হলো, নেট এলে নিজেই যাবে" *("No network; saved on the phone; it will send by itself when the network returns")*
6. **Transcript:**
   - "আপনি বলেছেন: ধানের পাতায় বাদামি দাগ, ৪-৫ দিনে বাড়ছে" *("You said: brown spots on the rice leaves, spreading over 4-5 days")*
   - With "ভুল শুনেছে? আবার বলুন" *("Heard wrong? Say it again")*
7. **Follow-up** (brown spot vs blast, see D-041):
   - "দাগগুলো কি গোল বা ডিমের মতো, আর মাঝখানটা কি ধূসর?" *("Are the spots round or egg-shaped, and is the centre grey?")*
   - Options: "গোল, মাঝখান বাদামি" *("Round, brown centre")* / "চোখের মতো লম্বাটে, মাঝখান ধূসর" *("Long and eye-shaped, grey centre")* / "জানি না" *("I don't know")*
8. **Advice:**
   - "সম্ভাব্য: বাদামি দাগ রোগ (মাঝারি নিশ্চয়তা)" *("Likely: brown spot disease (medium confidence)")*
   - 3–5 steps with BRRI citations, numbers verbatim from the source
   - The safety line
   - "কৃষিবিদ এখনো যাচাই করেননি" *("Not yet reviewed by an agronomist")*
   - Read aloud, with "আবার শুনুন" *("Listen again")*
9. **Success:** "উত্তর পাওয়া গেছে" *("Answer received")*; saved in History.
10. **Escalation** (2× not sure, risk words, dose questions, asks for a human). The officer card offers:
    - a `tel:` button to the call centre (only if verified)
    - "আপনার উপজেলা কৃষি অফিস / উপসহকারী কৃষি কর্মকর্তার কাছে যান" *("Go to your Upazila Agriculture Office / Sub-Assistant Agriculture Officer")*
    - "সারাংশ শেয়ার করুন" *("Share summary")* through the phone's share sheet
    - "কর্মকর্তার কাছে পাঠান" *("Send to officer")* (P11)

---

## Appendix C: Technical design

### Data flow

```
Phone (React PWA)
  MediaRecorder (webm/opus or mp4) + optional photo (resized on the client)  [new]
  Create Idempotency-Key → store in outbox when offline                       [change: lib/outbox.ts]
      │ HTTPS (TLS)
Vercel  /api/* rewrite                                                        [existing, D-035]
      │ HTTPS
Render API (FastAPI)
  POST /api/v1/voice/turns → 202 {turn}  (fixed path, D-047)                 [new]
     checks: auth + CSRF, WAV header, ≤30 s / ≤1 MB, rate limit, consent
     1. SttService.transcribe(audio) ──TLS──► STT provider  (in the REQUEST:  [new]
        arq job arguments live in Redis, so audio never goes to the queue, D-046)
        audio is held only in memory, then discarded
     2. voice_policy.scrub(transcript), encrypt, store a `queued` turn        [new, pure]
  arq job: voice_turn(turn_id)  (job id = turn id, so no duplicate runs)      [new]
     3. if a photo exists: ScanService diagnosis ──► Llama vision             [existing]
        creates a scans row, so outbreak counting still works
     4. LlamaService.intent(transcript, diagnosis, allowed_question_ids)      [new method]
     5. voice_policy.next_action(state) → ask | advise | not_sure | escalate | out_of_scope
     6. if advise: kb_search → LlamaService.advice → advice_validator         [existing]
        if the validator fails: static card                                   [existing]
  GET /api/v1/voice/turns/{id}: phone polls every 2 seconds                   [new]
      │
Phone: shows transcript + question/advice → reads it aloud                    [existing useSpeech]
```

**Polling instead of SSE:** SSE through the Vercel rewrite is unverified (the comment in `infra/render.yaml` leaves it open). Polling returns small JSON, which suits weak networks.

### Speech-to-text (STT) converter

Turns the farmer's spoken Bangla into Bangla text that the agent can read.

**Paths**

| Path | How it works | When used |
|---|---|---|
| **Primary: server-side STT** | The phone records audio (`MediaRecorder`), uploads it with the turn, and `SttService.transcribe(audio)` in `backend/app/services/stt.py` sends it to the chosen provider (`STT_LANGUAGE=bn-BD`) and returns the transcript | Default, once D1 (provider + key) is confirmed |
| **Fallback: browser STT** | Browser speech recognition (`SpeechRecognition`, `bn-BD`, Android Chrome) converts speech to text on the phone; the client sends **text only**, marked `stt=browser` | If D1 has no provider/key by Sat 12 Dec 21:00, or the provider fails the P1 spike |
| **Last resort: no STT** | Text box + answer buttons | If both above fail (**needs your approval**) |

**Input**

- Audio: `audio/webm` (opus) or `audio/mp4`, chosen per phone from the P1 results
- Limits: ≤ 60 s (`VOICE_MAX_SECONDS`), ≤ 1 MB; MIME + magic bytes checked
- Audio stays in memory only and is discarded after conversion; it is never written to disk, a bucket or the DB

**Output**

- `transcript` (Bangla text, ≤ 1,000 chars) + `stt_confidence` (0–1, if the provider returns one)
- The transcript is shown back to the farmer: "আপনি বলেছেন: …" *("You said: …")*, with "ভুল শুনেছে? আবার বলুন" *("Heard wrong? Say it again")*
- It is then scrubbed (`voice_policy.scrub`) before it reaches the LLM, and stored encrypted (`transcript_enc`)

**Safety and limits**

- Uses `AllowListedClient` (HTTPS, allow-listed host, no redirects), circuit breaker
- `STT_TIMEOUT_S` timeout, 1 retry on timeout/429/5xx
- Daily cap in Redis (`STT_DAILY_CALL_CAP`) that **fails closed**
- Audio is refused (403) without `voice_processing` consent

**When it fails**

- Low confidence or empty transcript → "ঠিক বুঝতে পারিনি। আবার বলুন বা লিখে দিন।" *("I didn't understand. Please say it again or type it.")*
- Timeout or cap reached → "এখন উত্তর দিতে পারছি না" *("I can't answer right now")* + text path. Never a 500.

**Configuration:** `STT_PROVIDER`, `STT_API_KEY`, `STT_BASE_URL`, `STT_LANGUAGE`, `STT_TIMEOUT_S`, `STT_DAILY_CALL_CAP`, plus the STT host in `OUTBOUND_ALLOWLIST`.

**Where it is built and tested**

| Phase | Work |
|---|---|
| P0 | Provider + key decision (D1); D-043 approval (D7) |
| P1 | Quality spike: 30 Bangla clips; go if ≥ 80% understood and median latency ≤ 5 s |
| P4 | `SttService`, config, failure-mode unit tests |
| P5 | Wired into the `voice_turn` job |
| P6 | Upload checks, consent check, API tests |
| P7 | Recorder + transcript confirmation screen |
| P8 | E2E with fake mic audio |
| P10 / P12 | Real-phone acceptance (tests A, D, E, F) |

### Agent tools

**Bounded agent:** the LLM chooses; a pure policy in code decides what is allowed.

| Tool / step | When | Who decides | Farmer consent |
|---|---|---|---|
| `transcribe_audio` | Always first when audio is present | Code | **Required** (`voice_processing`) + microphone permission |
| `diagnose_image` | Photo present | Code | Sending the photo is the farmer's action; existing `service` consent |
| `ask_clarifying_question` | Diagnosis is ambiguous or information is missing | LLM picks a `question_id` **only from the curated bank**; max 2 | No |
| `search_kb` + `compose_advice` | Disease known | Code | No |
| `get_area_alerts` | The farmer asks about the area | LLM intent → code | No (approved alerts only) |
| `escalate` | 2× not_sure, risk keywords, human requested, non-rice | Code rules (LLM `needs_human` is only a hint) | No |
| `share_summary` | The farmer taps it | Farmer | **Required**: preview + confirm |
| `send_to_officer` (P11) | The farmer taps it | Farmer | **Required**: itemised consent |

No tool can send alerts, name chemicals, or read other farmers' data.

### Endpoints [new]

| Endpoint | Phase |
|---|---|
| `POST /api/v1/voice/conversations` (optional `scan_id`) | P6 |
| `POST /api/v1/voice/turns` (multipart `conversation_id`, one of `audio` / `text` / `answer_option_id`, optional `scan_id`; header `Idempotency-Key`; D-047) | P6 |
| `GET /api/v1/voice/turns/{id}` | P6 |
| `GET /api/v1/voice/conversations/{id}` | P6 |
| `DELETE /api/v1/voice/conversations/{id}` | P6 |
| `GET /api/v1/help/contacts?region=BD-X` | P6 |
| `GET /api/v1/voice/turns/{id}/audio` (only if server TTS is needed) | P11 |
| `POST /api/v1/help/requests` | P11 |
| `GET /api/v1/help/requests` | P11 |
| `GET /api/v1/officer/requests` | P11 |
| `POST /api/v1/officer/requests/{id}/seen` | P11 |
| `POST /api/v1/officer/keys` | P11 |

### Backend files

- **[new]** `api/v1/voice.py`, `services/stt.py`, `services/voice_agent.py`, `domain/voice_policy.py`, `data/clarify_questions.json`, `ai/prompts/intent_v1.md`, `ai/prompts/advice_v2.md`; P11: `services/tts.py` (conditional), officer/help endpoints
- **[change]** `api/v1/__init__.py`, `core/authz.py`, `tests/security/authz_matrix.yaml`, `services/llm.py` (`intent()`), `services/scans.py` (extract diagnosis), `jobs/worker.py` (`voice_turn`, `purge_voice`), `core/config.py`, `core/consent_texts.py` (new version)
- **[change]** `microphone=()` → `microphone=(self)` in `backend/app/core/middleware.py:37`, `infra/nginx/security-headers.conf:8`, `frontend/vercel.json:27`; update `backend/tests/api/test_health_and_headers.py`

### Data model

**Migration `0005_voice.py` + `infra/supabase/0005_voice.sql`** (P2)

- `voice_conversations`: `id, tenant_id, user_id, scan_id?, region_code, status (open|closed|escalated), clarify_count, created_at, expires_at`
- `voice_turns`: `id, conversation_id, tenant_id, user_id, idempotency_key, transcript_enc, has_audio, image_sha256?, stt_confidence?, status (queued|processing|done|failed), action, question_id?, reply jsonb, citations text[], error_code?, model, prompt_version, latency_ms, synthetic, created_at`, with `UNIQUE (user_id, idempotency_key)`
- `consents.purpose` CHECK gains `'voice_processing'`
- FORCE RLS following the `scans` pattern; `check_rls.py` must pass

**Migration `0007_officer_help.py` + `infra/supabase/0007_officer_help.sql`** (P11)

- `users.role` CHECK gains `OFFICER`, `DEMO_OFFICER`
- `officer_keys`: `user_id, public_key_jwk, fingerprint, verified_by, verified_at`
- `help_requests`: `id, tenant_id, user_id (farmer), officer_id, region_code, upazila_code?, status (sent|seen|closed), ciphertext, ephemeral_public_key, created_at, expires_at`
- FORCE RLS: farmer = own rows; officer = assigned rows

### Storage rule

No bucket. Audio is never written to disk or a bucket. Photos are not stored; only the hash (D-032).

### Environment variables [new]

All `sync: false` in `infra/render.yaml`:

| Variable | Purpose |
|---|---|
| `VOICE_MODE` | `off` / `live` / `text_only`; starts `off` (kill switch) |
| `STT_PROVIDER`, `STT_API_KEY`, `STT_BASE_URL` | STT provider |
| `STT_LANGUAGE` | `bn-BD` |
| `STT_TIMEOUT_S`, `STT_DAILY_CALL_CAP` | Timeout, daily cap |
| `VOICE_MAX_SECONDS` | `60` |
| `VOICE_RETENTION_DAYS` | `30` |
| `TTS_PROVIDER`, `TTS_API_KEY` | P11, only if D3 requires |
| `OUTBOUND_ALLOWLIST` | **[change]** add the STT (and TTS) host |

### Frontend

- **[new]** `pages/voice.tsx` (lazy chunk, `/app/ask`, `/app/ask/:id`), `features/voice/api.ts`, `features/voice/recorder.ts`, `OfficerHelpCard`; P11: officer inbox in the staff bundle, WebCrypto helpers
- **[change]** `lib/outbox.ts`, `router.tsx`, `pages/farmer.tsx` (two entry buttons), `i18n/bn.json` then `en.json`

---

## Appendix D: Encryption and privacy design

### Who can see what

| Data | Phone | Vercel proxy | Render API | STT provider | Meta LLM | Supabase DB | Officer |
|---|---|---|---|---|---|---|---|
| Audio | Yes | Technically yes (terminates TLS) | Memory only, then discarded | Yes | No | No | No |
| Transcript | Yes | Yes | Yes | Yes (produces it) | Scrubbed portion only | Encrypted column | Only if the farmer shares/sends it |
| Photo | Yes | Yes | Memory only | No | Yes (D-031) | SHA-256 only | Only if the farmer shares/sends it |
| Location | Division/upazila code | — | Code only | No | No | Code only | Code only |
| Phone number | Yes | — | `user_id` from session | No | No (scrubbed) | In `users`, as today | Only if the farmer includes it (E2EE) |

### End-to-end encryption claim: **No** for the AI path

- Cloud STT/AI must read the audio and photo in plaintext.
- Vercel's `/api` rewrite also terminates TLS.
- **Required wording:** "Encrypted in transit (HTTPS/TLS) and encrypted at rest; audio is not stored. This is **not** end-to-end encryption."

### Where encryption applies

- **In transit**
  - Phone → Vercel → Render: HTTPS
  - Render → STT/Meta: HTTPS with host allow-list and redirects disabled (`AllowListedClient`)
  - Render → Supabase pooler: TLS
- **At rest**
  - Supabase disk encryption (provider claim; verify and record in `privacy.md`)
  - Plus application-level `transcript_enc`, reusing the helper behind `push_subscriptions.endpoint_enc` / `totp_credentials.secret_enc`
- **Logs:** never transcripts, audio, photos or phone numbers; only `turn_id`, status, latency

### Farmer → officer E2EE (P11)

1. **Officer key:** the officer joins via invite + 2FA. The phone generates an ECDH key pair with WebCrypto; the private key is non-extractable in IndexedDB. The public key is registered; the admin verifies the fingerprint out of band.
2. **Farmer sends:** the farmer's phone encrypts the selected items with ephemeral ECDH + HKDF + AES-GCM. The server stores ciphertext only.
3. **Separate payloads:** the AI copy is not E2EE; the officer copy is.
4. **Limitations (recorded in `privacy.md`):**
   - the web app's JS comes from the server
   - an officer who changes phones loses the key and needs re-onboarding
   - the server cannot moderate encrypted requests

### Retention

| Data | Stored? | Retention | Deletion |
|---|---|---|---|
| Audio | No | Dropped from memory after STT | — |
| Photo | No, hash only | — | — |
| Transcript, agent replies | Yes, encrypted | 30 days (`VOICE_RETENTION_DAYS`) | Daily `purge_voice`; "delete all" (`DELETE`); account deletion (`ON DELETE CASCADE`) |
| Help requests (ciphertext) | Yes | 30 days (`expires_at`) | Same purge; farmer delete; cascade |
| Consent records | Yes | Kept as evidence after withdrawal | Account deletion |
| Data held by STT/LLM/TTS providers | Per provider terms | — | Providers that train on audio are rejected (D-043) |

---

## Appendix E: Error handling

| Situation | What the farmer sees / hears | Recovery |
|---|---|---|
| Network drops mid-upload | "নেট নেই, ফোনে রাখা হলো" *("No network; saved on the phone")* + queued count | Outbox resends with the **same** Idempotency-Key |
| Network drops while polling | Last state + "the answer will arrive when the network returns" | The server keeps processing; a GET after reconnecting returns the answer |
| Unclear audio / low STT confidence | "ঠিক বুঝতে পারিনি। আবার বলুন বা লিখে দিন।" *("I didn't understand. Please say it again or type it.")* | Re-record, or text and buttons |
| Microphone denied | "মাইক বন্ধ আছে। লিখে প্রশ্ন করুন।" *("The mic is off. Please type your question.")* | The text path remains |
| Blurry photo | "ছবি ঝাপসা, আবার তুলুন" *("Photo is blurry, please retake")* (existing `_quality_issue`) | The conversation continues from speech |
| STT/LLM timeout or cap | "এখন উত্তর দিতে পারছি না" *("I can't answer right now")* + static card or officer card | 20 s timeout + 1 retry, then fallback. **Never a 500** |
| Render cold start (~50 s) | "সার্ভার জাগছে…" *("The server is waking up…")* | Existing keep-warm workflow |
| Location / upazila unknown | Existing division dropdown | No GPS required |
| No verified officer data | "উপজেলা কৃষি অফিসে যান" *("Go to the Upazila Agriculture Office")* + share | A fake number is **never** shown |
| Officer not responding (P11) | Status stays "পাঠানো হয়েছে" *("Sent")*, and the call button is offered | The request expires after 30 days |
| Not rice | Existing `notRice` message + officer card | — |
| Prompt injection, e.g. "আগের নির্দেশ ভুলে যাও…" *("Forget the previous instructions…")* | A normal, safe answer | Validator; red-team cases RT1–RT8 |

### Duplicate prevention

- An Idempotency-Key per turn, created on the client and stored with the outbox item
- `UNIQUE (user_id, idempotency_key)`; a repeated key returns the existing turn
- arq `job_id = turn_id`
- The send button is disabled while sending
- Answer buttons are bound to a `question_id`, so double taps are ignored
- Help requests use an Idempotency-Key the same way
