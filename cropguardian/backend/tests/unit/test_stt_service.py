"""Speech-to-text service (DECISIONS D-044): request shape, every failure mode, log hygiene."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from redis.exceptions import RedisError
from structlog.testing import capture_logs

from app.core.config import Settings
from app.core.http import AllowListedClient
from app.services.stt import (
    FAKE_TRANSCRIPT,
    MAX_KEYTERMS,
    SttService,
    SttUnavailableError,
    SttUnclearError,
    sniff_audio,
    transcript_from,
)

KEY = "not-a-real-key-stt"  # distinctive, so the "never logged" checks mean something
WEBM = b"\x1a\x45\xdf\xa3" + b"\x00" * 200
OGG = b"OggS" + b"\x00" * 200
MP4 = b"\x00\x00\x00\x20ftypM4A " + b"\x00" * 200
WAV = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 200


def settings(**kw: Any) -> Settings:
    base: dict[str, Any] = {
        "cg_env": "test",
        "voice_mode": "live",
        "stt_provider": "sarvam",
        "stt_api_key": KEY,
        "stt_daily_call_cap": 5,
    }
    base.update(kw)
    return Settings(_env_file=None, **base)  # type: ignore[arg-type]


class FakeRedis:
    def __init__(self, fail: bool = False) -> None:
        self.n = 0
        self.fail = fail

    async def incr(self, key: str) -> int:
        if self.fail:
            raise RedisError("down")
        self.n += 1
        return self.n

    async def expire(self, key: str, ttl: int) -> None:
        return None


def service(handler: Any, redis: Any = None, keyterms: tuple[str, ...] = (), **kw: Any):
    s = settings(**kw)
    client = AllowListedClient(
        frozenset(s.outbound_allowlist), transport=httpx.MockTransport(handler)
    )
    return SttService(s, redis if redis is not None else FakeRedis(), client, keyterms)


def ok(text: str = "ধানের পাতায় দাগ") -> httpx.Response:
    return httpx.Response(
        200, json={"request_id": "r1", "transcript": text, "language_code": "bn-IN"}
    )


# --- pure helpers -------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("data", "kind"),
    [(WEBM, "audio/webm"), (OGG, "audio/ogg"), (MP4, "audio/mp4"), (WAV, "audio/wav")],
)
def test_sniff_known_recordings(data: bytes, kind: str) -> None:
    assert sniff_audio(data) == kind


@pytest.mark.parametrize(
    "data", [b"", b"ID3\x03mp3", b"%PDF-1.7", b"\xff\xd8\xff\xe0jpeg", b"RIFF1234AVI "]
)
def test_sniff_rejects_everything_else(data: bytes) -> None:
    assert sniff_audio(data) is None


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"transcript": "  দাগ  ", "language_code": "bn-IN"}, ("দাগ", "bn-IN")),
        ({"transcript": "", "language_code": None}, ("", None)),
        ({"transcript": 12}, ("", None)),
        ([], ("", None)),
        (None, ("", None)),
    ],
)
def test_transcript_from(payload: Any, expected: tuple[str, str | None]) -> None:
    assert transcript_from(payload) == expected


# --- happy path and request shape ---------------------------------------------------------------
async def test_transcribe_sends_key_in_header_and_audio_as_multipart() -> None:
    seen: dict[str, Any] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"] = str(req.url)
        seen["key"] = req.headers.get("api-subscription-key")
        seen["body"] = req.content
        seen["type"] = req.headers.get("content-type", "")
        return ok()

    svc = service(handler, keyterms=("বাদামি দাগ", "ব্লাস্ট"))
    result = await svc.transcribe(WEBM, "audio/webm")
    assert result.text == "ধানের পাতায় দাগ" and result.language == "bn-IN"
    assert result.provider == "sarvam"
    assert seen["url"] == "https://api.sarvam.ai/speech-to-text"
    assert KEY not in seen["url"]  # never in the URL
    assert seen["key"] == KEY
    assert seen["type"].startswith("multipart/form-data")
    body = seen["body"]
    assert b'name="model"' in body and b"saaras:v4" in body
    assert b'name="language_code"' in body and b"bn-IN" in body
    assert b'filename="clip.webm"' in body and WEBM in body
    assert "ব্লাস্ট".encode() in body  # key terms bias the model towards disease names


async def test_keyterms_are_capped_and_cleaned() -> None:
    terms = ("", "x" * 65, *(f"term{i}" for i in range(80)))  # bad ones first
    svc = service(lambda req: ok(), keyterms=terms)
    assert len(svc.keyterms) == MAX_KEYTERMS
    assert svc.keyterms[0] == "term0"  # empty and over-long terms dropped


async def test_fake_provider_needs_no_key_and_no_network() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        raise AssertionError("no network call expected")

    svc = service(handler, stt_provider="fake", stt_api_key="")
    result = await svc.transcribe(OGG, "audio/ogg")
    assert result.text == FAKE_TRANSCRIPT and result.provider == "fake"


# --- refusals before any call -------------------------------------------------------------------
@pytest.mark.parametrize(
    "kw",
    [{"voice_mode": "off"}, {"voice_mode": "text_only"}, {"stt_provider": "browser"}],
)
async def test_no_audio_accepted_unless_live_server_stt(kw: dict[str, Any]) -> None:
    svc = service(lambda req: ok(), **kw)
    assert svc.accepts_audio is False
    with pytest.raises(SttUnavailableError, match="not_accepting_audio"):
        await svc.transcribe(WEBM, "audio/webm")


@pytest.mark.parametrize(
    ("data", "kind"),
    [(WEBM, "audio/ogg"), (b"%PDF-1.7", "audio/webm"), (WEBM, "video/webm"), (b"", "audio/wav")],
)
async def test_label_must_match_the_file_bytes(data: bytes, kind: str) -> None:
    calls = []
    svc = service(lambda req: calls.append(req) or ok())
    with pytest.raises(SttUnclearError):
        await svc.transcribe(data, kind)
    assert calls == []


async def test_missing_key_is_unavailable_without_a_call() -> None:
    calls = []
    svc = service(lambda req: calls.append(req) or ok(), stt_api_key="   ")
    with pytest.raises(SttUnavailableError, match="not_configured"):
        await svc.transcribe(WEBM, "audio/webm")
    assert calls == []


async def test_daily_cap_stops_calls() -> None:
    calls = []
    redis = FakeRedis()
    svc = service(lambda req: calls.append(req) or ok(), redis=redis, stt_daily_call_cap=2)
    await svc.transcribe(WEBM, "audio/webm")
    await svc.transcribe(WEBM, "audio/webm")
    with pytest.raises(SttUnavailableError, match="daily_cap"):
        await svc.transcribe(WEBM, "audio/webm")
    assert len(calls) == 2


@pytest.mark.parametrize("redis", [FakeRedis(fail=True), "none"])
async def test_cap_fails_closed_without_redis(redis: Any) -> None:
    calls = []
    svc = service(lambda req: calls.append(req) or ok(), redis=FakeRedis())
    svc.redis = None if redis == "none" else redis
    with pytest.raises(SttUnavailableError, match="daily_cap"):
        await svc.transcribe(WEBM, "audio/webm")
    assert calls == []


async def test_zero_cap_means_no_calls() -> None:
    svc = service(lambda req: ok(), stt_daily_call_cap=0)
    with pytest.raises(SttUnavailableError, match="daily_cap"):
        await svc.transcribe(WEBM, "audio/webm")


# --- provider failures --------------------------------------------------------------------------
@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
async def test_one_retry_on_busy_or_server_error_then_success(status: int) -> None:
    replies = [httpx.Response(status), ok("দ্বিতীয়বার")]
    svc = service(lambda req: replies.pop(0))
    assert (await svc.transcribe(WEBM, "audio/webm")).text == "দ্বিতীয়বার"


@pytest.mark.parametrize("status", [429, 503])
async def test_two_failures_give_up(status: int) -> None:
    calls = []
    svc = service(lambda req: calls.append(req) or httpx.Response(status))
    with pytest.raises(SttUnavailableError, match=f"http_{status}"):
        await svc.transcribe(WEBM, "audio/webm")
    assert len(calls) == 2  # exactly one retry


async def test_timeout_retries_once_then_gives_up() -> None:
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        raise httpx.ReadTimeout("slow", request=req)

    svc = service(handler)
    with pytest.raises(SttUnavailableError, match="ReadTimeout"):
        await svc.transcribe(WEBM, "audio/webm")
    assert len(calls) == 2


@pytest.mark.parametrize("status", [400, 413, 415, 422])
async def test_rejected_audio_is_unclear_not_retried(status: int) -> None:
    calls = []
    svc = service(lambda req: calls.append(req) or httpx.Response(status))
    with pytest.raises(SttUnclearError):
        await svc.transcribe(WEBM, "audio/webm")
    assert len(calls) == 1


@pytest.mark.parametrize("status", [401, 403, 404])
async def test_auth_and_other_errors_are_unavailable(status: int) -> None:
    svc = service(lambda req: httpx.Response(status))
    with pytest.raises(SttUnavailableError, match=f"http_{status}"):
        await svc.transcribe(WEBM, "audio/webm")


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        (httpx.Response(200, content=b"<html>"), "non_json_body"),
        (httpx.Response(200, json=["x"]), "non_object_body"),
    ],
)
async def test_unreadable_replies_are_unavailable(response: httpx.Response, reason: str) -> None:
    svc = service(lambda req: response)
    with pytest.raises(SttUnavailableError, match=reason):
        await svc.transcribe(WEBM, "audio/webm")


async def test_empty_transcript_is_unclear() -> None:
    svc = service(lambda req: ok("   "))
    with pytest.raises(SttUnclearError):
        await svc.transcribe(WEBM, "audio/webm")


async def test_host_outside_the_allow_list_is_blocked() -> None:
    calls = []
    svc = service(
        lambda req: calls.append(req) or ok(),
        stt_base_url="https://evil.example.com",
    )
    with pytest.raises(SttUnavailableError, match="OutboundBlockedError"):
        await svc.transcribe(WEBM, "audio/webm")
    assert calls == []


async def test_open_breaker_stops_calls() -> None:
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        return httpx.Response(500)

    svc = service(handler, redis=FakeRedis(), stt_daily_call_cap=100)
    reasons = []
    for _ in range(4):  # repeated 500s open the breaker
        with pytest.raises(SttUnavailableError) as exc:
            await svc.transcribe(WEBM, "audio/webm")
        reasons.append(exc.value.reason)
    assert "CircuitOpenError" in reasons
    made = len(calls)
    with pytest.raises(SttUnavailableError, match="CircuitOpenError"):
        await svc.transcribe(WEBM, "audio/webm")
    assert len(calls) == made  # once open, nothing goes out


# --- logs ---------------------------------------------------------------------------------------
async def test_logs_never_contain_key_audio_or_transcript() -> None:
    secret_words = "আমার গোপন কথা"
    with capture_logs() as logs:
        svc = service(lambda req: ok(secret_words))
        await svc.transcribe(WEBM, "audio/webm")
        failing = service(lambda req: httpx.Response(503))
        with pytest.raises(SttUnavailableError):
            await failing.transcribe(WEBM, "audio/webm")
    text = repr(logs)
    assert KEY not in text and secret_words not in text and "\\x1a" not in text
    events = {e["event"] for e in logs}
    assert {"stt_call", "stt_call_failed"} <= events
    call = next(e for e in logs if e["event"] == "stt_call")
    assert set(call) >= {"provider", "bytes", "latency_ms", "empty"}


async def test_aclose_closes_the_client() -> None:
    svc = service(lambda req: ok())
    await svc.aclose()
    with pytest.raises(RuntimeError):
        await svc.client._client.get("https://api.sarvam.ai/")
