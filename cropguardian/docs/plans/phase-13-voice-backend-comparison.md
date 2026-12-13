# Voice agent: Raisa's branch vs Apon's main (for choosing what goes on main)

Status 13 Dec 2026. `raisa/voice-agent` (P3-P8, commit 86e8dd7) vs `main` (PR #58). Merging the branch
into main conflicts in 23 files, so the team has to pick per part. Neither backend has made a real STT
call yet: Raisa's has no Meta audio test, Apon's has no Sarvam key.

| | Raisa's branch | Apon's main |
|---|---|---|
| **Farmer screen (frontend)** | **Built**: voice page, recorder, consent sheet, question buttons, advice card + read-aloud, officer card, share preview, offline outbox, delete; 24 unit tests incl. axe | **None** (API + contract doc only) |
| **End-to-end tests** | **5 journeys × bn/en, 10/10 green**, production CSP, 0 violations | None |
| Speech-to-text | Meta `muse-spark-1.2` (reuses the LLM key; Meta calls audio "not fully supported") | **Sarvam `saaras:v4`** (best Bangla CER in an independent benchmark; separate key and account) |
| Audio format | Phone converts to 16 kHz WAV (extra code on the phone) | **Phone's own format** (WebM/MP4/OGG/WAV), no conversion |
| No-server-STT fallback | **Browser speech recognition** in `text_only` | `browser` provider option |
| Photo in a turn | Links an existing scan (`?scan=`) | **Upload in the turn** (creates a scan, outbreak counting kept) |
| Turn processing | Transcribe in the request, then arq job with the turn id only | In-process background task (audio never in Redis) |
| Consent | `/voice/consent` | **Generic `/me/consents`** (`voice_processing`) |
| Agent actions | ask / advise / not_sure / escalate / out_of_scope / **area alerts** | ask / advise / not_sure / escalate / out_of_scope (+ off_topic, dose escalation) |
| Escalation | risk words, human request, 2nd "not sure"; verified-only call buttons | same idea; 2nd "not sure"; `call_centre: null` (office guidance) |
| Test-only STT | `fake` (refused in production) | `fake` (refused unless voice off) |
| Backend tests | 1181 passed | 1155 passed (46 voice API) |
| Security review | No findings >= 8/10 (`docs/security-reviews/phase-13.md`) | No file in `docs/security-reviews/` |

## Options

1. **Apon's backend + Raisa's screen (recommended).** Keep main's backend (Sarvam, phone formats,
   photo-in-turn, generic consent). Port the voice screen and E2E journeys onto main's contract
   (`docs/plans/phase-13-voice-api-contract.md`): endpoints, consent, `transcribed`/`timeout` statuses,
   90 s poll cap; drop the WAV conversion. Optionally carry over area alerts and the browser STT
   fallback. Estimate 3-4 h, then the E2E journeys rerun. Needs a Sarvam key on Render.
2. **Raisa's backend replaces main's.** One merge resolution taking the branch side on the 23 files;
   main's 0005 tables must still match what Supabase gets. Works with the Meta key we already have,
   but Meta's audio support is unproven and Apon's Sarvam work is dropped.
3. **Mix per part** (e.g. main's STT + Raisa's policy): most merge work, highest risk before 14 Dec.

The farmer screen is the part only Raisa has; the STT provider choice (Sarvam key vs Meta key) is the
main deciding factor for the backend.
