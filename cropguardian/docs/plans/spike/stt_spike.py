"""Phase 1 spike (throwaway, not part of the app): send 16 kHz WAV clips to a speech-to-text
candidate and write transcripts + latency to a CSV for two Bangla speakers to rate.

Candidate implemented: Meta Model API chat completions with an `input_audio` part
(docs: dev.meta.ai "Video and audio understanding"; audio examples use muse-spark-1.2,
and Meta warns that audio on muse-spark-1.3 is degraded).

Usage (key from the environment, never printed):
    set META_API_KEY=...            (PowerShell: $env:META_API_KEY="...")
    python -I stt_spike.py --clips <folder of .wav> --out results-meta.csv [--model muse-spark-1.2]
"""

from __future__ import annotations

import argparse
import base64
import csv
import json
import os
import statistics
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

PROMPT = (
    "Transcribe this audio exactly as spoken. It is Bangla (Bengali) from a rice farmer in "
    "Bangladesh and may use a regional dialect. Write it in Bengali script only. "
    "Output only the transcript, nothing else."
)
MAX_BYTES = 4 * 1024 * 1024


def clean_key(raw: str) -> str:
    key = raw.strip().strip("\"'").strip()
    return key[7:].strip() if key.lower().startswith("bearer ") else key


def transcribe_meta(wav: bytes, *, key: str, base_url: str, model: str, timeout: float) -> str:
    body = {
        "model": model,
        "temperature": 0,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": PROMPT},
                    {
                        "type": "input_audio",
                        "input_audio": {"data": base64.b64encode(wav).decode("ascii"), "format": "wav"},
                    },
                ],
            }
        ],
    }
    req = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (fixed https base URL)
        payload = json.loads(resp.read().decode("utf-8"))
    content = payload["choices"][0]["message"]["content"]
    if isinstance(content, list):
        content = "".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
    return str(content).strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--clips", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--model", default="muse-spark-1.2")
    ap.add_argument("--base-url", default="https://api.meta.ai/v1")
    ap.add_argument("--timeout", type=float, default=30.0)
    args = ap.parse_args()

    if not args.base_url.startswith("https://"):
        print("base URL must be https", file=sys.stderr)
        return 2
    key = clean_key(os.environ.get("META_API_KEY", ""))
    if not key:
        print("META_API_KEY is not set", file=sys.stderr)
        return 2
    clips = sorted(p for p in args.clips.glob("*.wav") if p.is_file())
    if not clips:
        print(f"no .wav files in {args.clips}", file=sys.stderr)
        return 2

    latencies: list[int] = []
    with args.out.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["clip", "model", "latency_ms", "status", "transcript", "understood (yes/no, rater 1)", "understood (yes/no, rater 2)"])
        for clip in clips:
            data = clip.read_bytes()
            if len(data) > MAX_BYTES:
                writer.writerow([clip.name, args.model, "", "skipped: over 4 MB", "", "", ""])
                continue
            started = time.monotonic()
            try:
                text = transcribe_meta(data, key=key, base_url=args.base_url, model=args.model, timeout=args.timeout)
                status = "ok"
            except urllib.error.HTTPError as exc:
                text, status = "", f"http_{exc.code}"
            except (urllib.error.URLError, TimeoutError, KeyError, IndexError, ValueError) as exc:
                text, status = "", type(exc).__name__
            ms = int((time.monotonic() - started) * 1000)
            if status == "ok":
                latencies.append(ms)
            writer.writerow([clip.name, args.model, ms, status, text, "", ""])
            print(f"{clip.name}: {status} {ms} ms")

    if latencies:
        print(f"ok {len(latencies)}/{len(clips)}, median latency {int(statistics.median(latencies))} ms")
    print(f"written: {args.out}  (now two Bangla speakers fill the 'understood' columns)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
