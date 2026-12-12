# Phase 1 spike: Bangla speech-to-text, recording formats, Bangla voices

Status: **tools ready and tested; measurements on real phones and real voices PENDING** (Sat 12 Dec 2026).
Plan: `plan.md` §4 P1. Decision to make: **D1** (which speech-to-text path), **D2** (Meta audio), **D3** (Bangla TTS).

Nothing here is production code. Voice clips are personal data: **never commit them.** Keep them outside the repo
(for example `D:\Downloads\cg-scratch\clips\`) and delete them after the spike.

---

## 1. Research (desk check, Sat 12 Dec 2026)

### 1.1 Meta Model API (the vendor we already use, D2)

- Audio input **is** supported through Chat Completions as an `input_audio` content part (`{data: <base64>, format: "wav"}`), and through the Responses API.
- Meta's own docs warn: *"Audio understanding in Muse Spark 1.3 is currently not fully supported, and response quality for requests including audio content may be degraded."* Their audio examples use **`muse-spark-1.2`**. The app currently uses `muse-spark-1.3` (D-040), so audio would need `muse-spark-1.2`.
- Formats named in the visible docs: `audio/wav`, `audio/mpeg`. **Not** webm/opus or mp4, which are what phones record. So the phone must convert to WAV (proven in this spike, see §3) or the server must transcode.
- Meta also has a dedicated `muse-voice-transcribe-1.0` model (70+ languages; reported $0.18 per audio hour), but per third-party docs it is **realtime WebSocket only** (16/24 kHz PCM), not a simple file upload.
- No Bangla accuracy figures were found for Meta models.
- **Advantage:** no new account or vendor, the key already exists on Render, and the host is already on the allow-list. Under D-031 the photo already goes to Meta.

### 1.2 Independent Bangla benchmark (Riverborn, tested Sept 2026, 1,001 real Bangla clips)

| Rank | Provider / model | Language code | Character error rate | Word error rate | Mean response | Cost / audio hour |
|---|---|---|---|---|---|---|
| 1 | Sarvam AI `saarika:v2.5` | bn-IN | 6.9% | 18.2% | 0.99 s | $0.36 |
| 2 | Soniox `stt-async-v5` | bn | 8.1% | 21.5% | 7.58 s | $0.10 |
| 3 | Deepgram `nova-3` | bn | 10.1% | 23.9% | 2.15 s | $0.26 |
| 4 | Google `gemini-2.5-flash` | (in prompt) | 13.3% | 27.0% | 3.85 s | $0.12 |
| 5 | ElevenLabs `scribe_v1` | ben | 14.7% | 26.0% | 1.39 s | $0.22 |
| 6 | Google Cloud STT `chirp_2` | bn-BD | 21.9% | 41.4% | 4.13 s | $1.12 |
| 7 | OpenAI `gpt-4o-transcribe` | bn | 28.7% | 45.1% | 1.11 s | $0.36 |
| 8 | Groq `whisper-large-v3` | bn | 30.7% | 71.7% | 0.66 s | $0.38 |

**Caveat:** the test set was mostly read and broadcast speech. It **excluded regional dialects** and did not test phone audio or field noise. Our farmers will speak dialect, outdoors. So our own clips (§4) decide, not this table.

**Cost per farmer question:** a 30 s question is about $0.003 at $0.36/hour, so cost is not the deciding factor.

### 1.3 Browser speech recognition (the no-key fallback)

- Chrome on Android exposes `webkitSpeechRecognition`. The audio is processed by Google, so the consent text must say so (D-043 point 6).
- Not available in every browser: Safari support varies, and Samsung Internet is unverified. The spike page reports it per phone.

---

## 2. Candidates to measure

| Path | Needs | Status |
|---|---|---|
| **A. Meta `muse-spark-1.2`**, server-side, WAV | The Meta key (on Render; Apon/Raisa to provide locally as `META_API_KEY`) | Script ready: `docs/plans/spike/stt_spike.py` |
| **B. Sarvam `saarika:v2.5`** (best benchmark) | New account + key tonight | Not started; add to the script only if chosen |
| **C. Browser speech recognition** | An Android phone with Chrome | Page ready: `docs/plans/spike/voice-spike.html` |

**Recommended order:**
1. Run C on the phone **now**; it needs no key and also records the clips.
2. Run A on the same clips as soon as the Meta key is available locally.
3. Only if both fail the gate, create a Sarvam (or Deepgram) account.

**Gate (from the plan):** ≥ 80% of clips "meaning understood" (two Bangla speakers rate) **and** median latency ≤ 5 s.

---

## 3. What was verified on this laptop (headless Chromium 156, fake microphone)

| Check | Result |
|---|---|
| Page loads in a secure context (localhost) | yes |
| Recording formats supported | `audio/webm;codecs=opus` yes, `audio/webm` yes, `audio/mp4` yes, `audio/mp4;codecs=mp4a.40.2` yes, `audio/ogg;codecs=opus` no, `audio/aac` no, `audio/wav` no |
| Recording size | 2.4 s of webm/opus ≈ 29 KB, so **60 s ≈ 0.7 MB** (fits the planned 1 MB limit) |
| Conversion to 16 kHz mono WAV in the browser (for Meta) | works: valid RIFF/WAVE, 16,000 Hz. 2.4 s ≈ 75 KB, so **30 s ≈ 0.96 MB and 60 s ≈ 1.9 MB** |
| Consent gate, speaker ID required, double-rating ignored, two-tap "clear all" | all work |
| JavaScript errors | none |
| Browser speech recognition | present, but headless Chrome has no speech service, so it returns nothing. **Must be measured on a real phone.** |
| `stt_spike.py` | compiles; refuses to run without `META_API_KEY`; never prints the key |

**Consequence for the design if Meta (A) is chosen:** the upload limit must be WAV-sized. Either cap recordings at **30 s** with a 1 MB limit, or keep 60 s with a **2 MB** limit. This is decided after the measurements.

---

## 4. How to run the phone test (Android, about 30 minutes for 30 clips)

**Option 1: USB cable (recommended; nothing exposed on the network)**

1. Laptop: `cd cropguardian/docs/plans/spike` then `python -I -m http.server 8765 --bind 127.0.0.1`
2. Phone: Settings → Developer options → enable **USB debugging**; connect the cable; allow the laptop.
3. Laptop Chrome: open `chrome://inspect/#devices` → **Port forwarding…** → add `8765` → `localhost:8765` → tick *Enable port forwarding*.
4. Phone Chrome: open `http://localhost:8765/voice-spike.html`. This counts as a secure context, so the mic works.

**Option 2: no cable (same Wi-Fi)**

1. Laptop: `python -I -m http.server 8765 --bind 0.0.0.0`. This exposes the folder on the local network; stop it right after.
2. Phone Chrome: `chrome://flags` → *Insecure origins treated as secure* → add `http://<laptop-IP>:8765` → Relaunch.
3. Open `http://<laptop-IP>:8765/voice-spike.html`.

iPhone Safari and Samsung Internet cannot use these shortcuts. They are tested in P10 on the hosted HTTPS site.

**On the page:**

1. Section 1: note the formats, whether speech recognition is available, and the Bangla voices. Tap **Speak a Bangla sample** and judge whether it is clear Bangla (D3).
2. Section 2: tick consent, enter a speaker ID (S1, S2, S3; no names), choose the background noise.
3. For each of the 10 prompts: **Start recording** → say it in your own words → **Stop** → **Download clip as 16 kHz WAV** (for test A) → rate **Yes / No**.
4. Repeat for 3 speakers (30 clips; minimum 15). Do at least a third of them outdoors.
5. Section 3: **Export results (JSON)**.
6. Move the WAVs and the JSON to `D:\Downloads\cg-scratch\clips\` (outside the repo).

**Test A (Meta):** from the laptop, with the key set only in that terminal:

```
$env:META_API_KEY="..."          # PowerShell; or: set META_API_KEY=... in cmd
python -I docs/plans/spike/stt_spike.py --clips D:\Downloads\cg-scratch\clips --out D:\Downloads\cg-scratch\results-meta.csv
```

Two Bangla speakers then fill the two "understood" columns in the CSV.

---

## 5. Results (to be filled in)

### 5.1 Per phone

| Phone / browser | Secure context | webm/opus | mp4 | Speech recognition | Bangla TTS voice (name, on device?) | TTS clear? |
|---|---|---|---|---|---|---|
| | | | | | | |

### 5.2 Per speech-to-text path

| Path | Clips | Understood (rater 1) | Understood (rater 2) | Both agree "yes" | Median latency | Gate |
|---|---|---|---|---|---|---|
| C. Browser | | | | | | |
| A. Meta `muse-spark-1.2` | | | | | | |
| B. (only if needed) | | | | | | |

### 5.3 Decision

- D1 (speech-to-text path):
- D2 (Meta audio):
- D3 (Bangla TTS):
- Upload limit (30 s / 1 MB or 60 s / 2 MB):

---

## Sources

- Meta Model API, "Video and audio understanding": https://dev.meta.ai/docs/video-understanding (accessed 12 Dec 2026)
- LiteLLM, Meta Model API provider notes: https://docs.litellm.ai/docs/providers/meta (accessed 12 Dec 2026)
- Riverborn, Bangla Speech-to-Text Benchmark 2026: https://riverborn.com/research/bangla-speech-to-text-benchmark (accessed 12 Dec 2026)
- Benchmark code: https://github.com/riverbornai/bangla-speech-to-text-benchmark (accessed 12 Dec 2026)
- Google Cloud Speech-to-Text V2 supported languages: https://cloud.google.com/speech-to-text/docs/speech-to-text-supported-languages (accessed 12 Dec 2026)
- Azure Speech language support: https://learn.microsoft.com/en-us/azure/ai-services/speech-service/language-support (accessed 12 Dec 2026)
- ElevenLabs speech-to-text: https://elevenlabs.io/docs/overview/capabilities/speech-to-text (accessed 12 Dec 2026)
