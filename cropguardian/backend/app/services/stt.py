"""Speech-to-text for the voice agent (phase 13, DECISIONS D-044): Sarvam AI `saaras:v4`, Bangla.

Why Sarvam: the lowest Bangla error rate in an independent 1,001-clip benchmark (6.9% CER, ~1 s),
REST for clips under 30 s, and it accepts the formats phones record (WebM/Opus, MP4/AAC, OGG, WAV).

Safety properties (same pattern as `services/llm.py`):
- every call goes through `AllowListedClient` (https, allow-listed host, no redirects, breaker);
- a timeout, ONE retry on timeout / 429 / 5xx, then the caller shows "type your question instead";
- a per-day call cap in Redis stops runaway spend, and fails CLOSED if Redis is unreachable;
- the audio is held in memory only and never written anywhere; the API key, the audio and the
  transcript are never logged (only provider, status, size and latency).
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.clock import utcnow
from app.core.config import Settings
from app.core.http import (
    AllowListedClient,
    CircuitBreaker,
    CircuitOpenError,
    HTTPError,
    OutboundBlockedError,
)
from app.core.logging import get_logger

log = get_logger("cg.stt")

# What phones record (MediaRecorder: Chrome/Android = WebM/Opus, Safari/iOS = MP4/AAC) and what
# Sarvam accepts. The upload check compares the file's magic bytes too, not just this label.
AUDIO_TYPES: dict[str, str] = {
    "audio/webm": "webm",
    "audio/ogg": "ogg",
    "audio/mp4": "m4a",
    "audio/wav": "wav",
}
FAKE_TRANSCRIPT = "ধানের পাতায় বাদামি দাগ, চার পাঁচ দিনে বাড়ছে"
MAX_KEYTERMS = 50
_RETRY = (429, 500, 502, 503, 504)
_BAD_AUDIO = (400, 413, 415, 422)
HTTP_OK = 200


class SttUnavailableError(Exception):
    """No transcript right now: not configured, cap reached, breaker open, network or bad status."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class SttUnclearError(Exception):
    """The service answered, but there is no usable speech (silence, noise, unreadable audio)."""


@dataclass(frozen=True)
class SttResult:
    text: str
    language: str | None
    latency_ms: int
    provider: str


def sniff_audio(data: bytes) -> str | None:
    """Content type from the file's first bytes; None when it is not a supported recording."""
    if data[:4] == b"\x1a\x45\xdf\xa3":
        return "audio/webm"  # EBML header (WebM/Matroska)
    if data[:4] == b"OggS":
        return "audio/ogg"
    if data[4:8] == b"ftyp":
        return "audio/mp4"
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "audio/wav"
    return None


def transcript_from(payload: Any) -> tuple[str, str | None]:
    """(transcript, language) from Sarvam's reply; an empty transcript means unclear audio."""
    if not isinstance(payload, dict):
        return "", None
    text = payload.get("transcript")
    language = payload.get("language_code")
    return (
        text.strip() if isinstance(text, str) else "",
        language if isinstance(language, str) else None,
    )


class SttService:
    def __init__(
        self,
        settings: Settings,
        redis: Redis | None,
        client: AllowListedClient | None = None,
        keyterms: tuple[str, ...] = (),
    ) -> None:
        self.settings = settings
        self.redis = redis
        self.keyterms = tuple(k for k in keyterms if k and len(k) <= 64)[:MAX_KEYTERMS]
        self.client = client or AllowListedClient(
            frozenset(settings.outbound_allowlist),
            connect_timeout=5.0,
            read_timeout=settings.stt_timeout_s,
            breaker=CircuitBreaker(threshold=4, reset_seconds=60.0),
        )

    @property
    def provider(self) -> str:
        return self.settings.stt_provider

    @property
    def accepts_audio(self) -> bool:
        """Whether the server transcribes uploads (browser STT sends text, never audio)."""
        return self.settings.voice_mode == "live" and self.provider in ("sarvam", "fake")

    async def _within_cap(self) -> bool:
        cap = self.settings.stt_daily_call_cap
        if cap <= 0 or self.redis is None:
            return False
        key = f"cg:stt_calls:{utcnow().date().isoformat()}"
        try:
            count = int(await self.redis.incr(key))
            if count == 1:
                await self.redis.expire(key, 2 * 86400)
        except (RedisError, OSError):
            return False  # fail closed: no budget check, no spend
        return count <= cap

    async def transcribe(self, audio: bytes, content_type: str) -> SttResult:
        if not self.accepts_audio:
            raise SttUnavailableError("not_accepting_audio")
        if content_type not in AUDIO_TYPES or sniff_audio(audio) != content_type:
            raise SttUnclearError("unsupported audio")
        if self.provider == "fake":
            return SttResult(FAKE_TRANSCRIPT, "bn-IN", 0, "fake")
        if not self.settings.stt_api_key.strip():
            raise SttUnavailableError("not_configured")
        if not await self._within_cap():
            raise SttUnavailableError("daily_cap")
        started = time.monotonic()
        try:
            payload = await self._post(audio, content_type)
        except SttUnavailableError as exc:
            log.warning("stt_call_failed", provider=self.provider, reason=exc.reason)
            raise
        latency_ms = int((time.monotonic() - started) * 1000)
        text, language = transcript_from(payload)
        log.info(
            "stt_call",
            provider=self.provider,
            bytes=len(audio),
            latency_ms=latency_ms,
            empty=not text,
        )
        if not text:
            raise SttUnclearError("empty transcript")
        return SttResult(text, language, latency_ms, self.provider)

    async def _post(self, audio: bytes, content_type: str) -> dict[str, Any]:
        url = self.settings.stt_base_url.rstrip("/") + "/speech-to-text"
        headers = {"api-subscription-key": self.settings.stt_api_key.strip()}
        form = {
            "model": self.settings.stt_model,
            "language_code": self.settings.stt_language,
            "mode": "transcribe",
        }
        if self.keyterms:
            form["keyterms"] = json.dumps(list(self.keyterms), ensure_ascii=False)
        files = {"file": (f"clip.{AUDIO_TYPES[content_type]}", audio, content_type)}
        last = "unknown"
        for _attempt in range(2):  # one retry
            try:
                response = await self.client.request(
                    "POST", url, headers=headers, data=form, files=files
                )
            except (OutboundBlockedError, CircuitOpenError) as exc:
                raise SttUnavailableError(type(exc).__name__) from exc
            except HTTPError as exc:
                last = type(exc).__name__
                continue
            if response.status_code in _RETRY:
                last = f"http_{response.status_code}"
                continue
            if response.status_code in _BAD_AUDIO:
                raise SttUnclearError(f"http_{response.status_code}")
            if response.status_code != HTTP_OK:
                raise SttUnavailableError(f"http_{response.status_code}")
            try:
                payload = response.json()
            except ValueError as exc:
                raise SttUnavailableError("non_json_body") from exc
            if not isinstance(payload, dict):
                raise SttUnavailableError("non_object_body")
            return payload
        raise SttUnavailableError(last)

    async def aclose(self) -> None:
        await self.client.aclose()
