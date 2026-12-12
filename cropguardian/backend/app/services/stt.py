"""Speech-to-text for voice questions (plan.md P4, DECISIONS D-043).

Provider: Meta Model API chat completions with an `input_audio` WAV part, model `muse-spark-1.2`
(Meta documents audio on muse-spark-1.3 as "not fully supported").

Safety properties (same as `services/llm.py`):
- the audio is validated as mono 16-bit PCM WAV within the length/size limits BEFORE any call;
- every call goes through `AllowListedClient` (https, allow-listed host, no redirects, breaker);
- timeout, ONE retry on timeout / 5xx / 429, then the caller falls back to the text path;
- a per-day call cap in Redis; if Redis is unreachable the cap fails CLOSED;
- the audio is held in memory only and never stored or logged; the transcript, the key and the audio
  are never logged (only model, status, latency, duration).
"""

from __future__ import annotations

import base64
import re
import time
from dataclasses import dataclass

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.clock import utcnow
from app.core.config import Settings
from app.core.http import AllowListedClient, CircuitBreaker
from app.core.logging import get_logger
from app.domain.audio import AudioError, parse_wav
from app.services.llm import LlmUnavailableError, clean_api_key, content_text, post_chat

log = get_logger("cg.stt")
MAX_TRANSCRIPT = 1000
# STT_PROVIDER=fake (development/test only): "brown spots are showing on the leaves"
FAKE_TRANSCRIPT = "পাতায় বাদামি দাগ দেখা যাচ্ছে"
_BENGALI = re.compile(r"[ঀ-৿]")
_LETTER = re.compile(r"[^\W\d_]")
_FENCE = re.compile(r"^```[a-z]*\s*|\s*```$", re.IGNORECASE)
PROMPT = (
    "Transcribe this audio exactly as spoken. It is Bangla (Bengali) from a rice farmer in "
    "Bangladesh and may use a regional dialect. Write it in Bengali script only. "
    "If nothing is said or it is not speech, output nothing. Output only the transcript."
)


class SttUnavailableError(Exception):
    """No transcript: not configured, cap reached, bad audio, or the provider failed.
    `reason` is a short code safe to store (never contains audio, text or the key)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Transcript:
    text: str
    bangla_ratio: float  # share of letters in Bengali script (0..1); low = probably misheard
    model: str
    latency_ms: int
    seconds: float


def bangla_ratio(text: str) -> float:
    letters = _LETTER.findall(text)
    if not letters:
        return 0.0
    return sum(1 for c in letters if _BENGALI.match(c)) / len(letters)


def clean_transcript(raw: str) -> str:
    text = _FENCE.sub("", raw.strip()).strip().strip("\"'“”").strip()
    return " ".join(text.split())[:MAX_TRANSCRIPT]


class SttService:
    def __init__(
        self,
        settings: Settings,
        redis: Redis | None,
        client: AllowListedClient | None = None,
    ) -> None:
        self.settings = settings
        self.redis = redis
        self.client = client or AllowListedClient(
            frozenset(settings.outbound_allowlist),
            connect_timeout=5.0,
            read_timeout=settings.stt_timeout_s,
            breaker=CircuitBreaker(threshold=4, reset_seconds=60.0),
        )

    @property
    def api_key(self) -> str:
        return clean_api_key(self.settings.stt_api_key or self.settings.llama_api_key)

    @property
    def configured(self) -> bool:
        s = self.settings
        if s.voice_mode != "live":
            return False
        if s.stt_provider == "fake":
            return not s.is_production
        return s.stt_provider == "meta" and bool(self.api_key)

    async def _within_cap(self) -> bool:
        cap = self.settings.stt_daily_call_cap
        if cap <= 0 or self.redis is None:
            return False
        key = f"cg:stt_calls:{utcnow().date().isoformat()}"
        try:
            count = int(await self.redis.incr(key))
            if count == 1:
                await self.redis.expire(key, 2 * 86400)
        except RedisError:
            return False  # fail closed: no budget check, no spend
        return count <= cap

    async def transcribe(self, wav: bytes) -> Transcript:
        if not self.configured:
            raise SttUnavailableError("not_configured")
        try:
            info = parse_wav(
                wav,
                max_seconds=float(self.settings.voice_max_seconds),
                max_bytes=self.settings.voice_max_audio_kb * 1024,
            )
        except AudioError as exc:
            raise SttUnavailableError(f"audio_{exc.reason}") from exc
        if self.settings.stt_provider == "fake":
            log.info("stt_call", model="fake", latency_ms=0, seconds=round(info.seconds, 1))
            return Transcript(FAKE_TRANSCRIPT, 1.0, "fake", 0, info.seconds)
        if not await self._within_cap():
            raise SttUnavailableError("daily_cap")
        body = {
            "model": self.settings.stt_model,
            "temperature": 0,
            "max_completion_tokens": 600,
            "reasoning_effort": "minimal",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": PROMPT},
                        {
                            "type": "input_audio",
                            "input_audio": {
                                "data": base64.b64encode(wav).decode("ascii"),
                                "format": "wav",
                            },
                        },
                    ],
                }
            ],
        }
        started = time.monotonic()
        try:
            payload = await post_chat(self.client, self.settings.stt_base_url, self.api_key, body)
        except LlmUnavailableError as exc:
            log.warning("stt_call_failed", reason=exc.reason, seconds=round(info.seconds, 1))
            raise SttUnavailableError(exc.reason) from exc
        latency_ms = int((time.monotonic() - started) * 1000)
        text = clean_transcript(content_text(payload))
        ratio = bangla_ratio(text)
        log.info(
            "stt_call",
            model=self.settings.stt_model,
            latency_ms=latency_ms,
            seconds=round(info.seconds, 1),
            empty=not text,
            bangla_ratio=round(ratio, 2),
        )
        if not text:
            raise SttUnavailableError("empty_transcript")
        return Transcript(
            text=text,
            bangla_ratio=ratio,
            model=self.settings.stt_model,
            latency_ms=latency_ms,
            seconds=info.seconds,
        )

    async def aclose(self) -> None:
        await self.client.aclose()
