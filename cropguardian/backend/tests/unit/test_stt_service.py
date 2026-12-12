"""Unit tests for the speech-to-text service (plan.md P4, DECISIONS D-043). No network: MockTransport."""

from __future__ import annotations

import base64
import json
from typing import Any

import httpx
import pytest
from redis.exceptions import RedisError

from app.core.config import Settings
from app.core.http import AllowListedClient
from app.services import stt as stt_module
from app.services.stt import SttService, SttUnavailableError, bangla_ratio, clean_transcript
from tests.unit.test_audio import wav

AUDIO = wav(2.0)


def settings(**kw: Any) -> Settings:
    base = {
        "cg_env": "test",
        "voice_mode": "live",
        "llama_api_key": "llama-key-0123456789",
        "stt_daily_call_cap": 5,
    }
    base.update(kw)
    return Settings(_env_file=None, **base)  # type: ignore[arg-type]


class FakeRedis:
    def __init__(self, fail: bool = False) -> None:
        self.n = 0
        self.fail = fail
        self.keys: list[str] = []

    async def incr(self, key: str) -> int:
        if self.fail:
            raise RedisError("down")
        self.keys.append(key)
        self.n += 1
        return self.n

    async def expire(self, key: str, ttl: int) -> None:
        return None


def service(handler: Any, redis: Any = None, **kw: Any) -> SttService:
    s = settings(**kw)
    client = AllowListedClient(
        frozenset(s.outbound_allowlist), transport=httpx.MockTransport(handler)
    )
    return SttService(s, FakeRedis() if redis is None else redis, client)


def reply(text: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})


def never(req: httpx.Request) -> httpx.Response:  # pragma: no cover - must not be called
    raise AssertionError("the provider must not be called")


async def test_happy_path_sends_wav_to_muse_spark_1_2_and_returns_bangla_text() -> None:
    seen: dict[str, Any] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"] = str(req.url)
        seen["auth"] = req.headers["authorization"]
        seen["body"] = json.loads(req.content)
        return reply("ধানের পাতায় বাদামি দাগ")

    t = await service(handler).transcribe(AUDIO)
    assert t.text == "ধানের পাতায় বাদামি দাগ" and t.bangla_ratio == 1.0
    assert t.model == "muse-spark-1.2" and t.seconds == pytest.approx(2.0)
    assert seen["url"] == "https://api.meta.ai/v1/chat/completions"
    assert seen["auth"] == "Bearer llama-key-0123456789"
    body = seen["body"]
    assert body["model"] == "muse-spark-1.2"
    assert "response_format" not in body  # a transcript is plain text, not JSON
    part = body["messages"][0]["content"][1]
    assert part["type"] == "input_audio" and part["input_audio"]["format"] == "wav"
    assert base64.b64decode(part["input_audio"]["data"]) == AUDIO


async def test_a_dedicated_stt_key_wins_over_the_llm_key() -> None:
    seen: dict[str, str] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["auth"] = req.headers["authorization"]
        return reply("দাগ")

    await service(handler, stt_api_key=' "Bearer stt-key" ').transcribe(AUDIO)
    assert seen["auth"] == "Bearer stt-key"


@pytest.mark.parametrize(
    "kw",
    [
        {"voice_mode": "off"},
        {"voice_mode": "text_only"},
        {"stt_provider": "disabled"},
        {"llama_api_key": "", "stt_api_key": ""},
    ],
)
async def test_not_configured_never_calls_out(kw: dict[str, Any]) -> None:
    with pytest.raises(SttUnavailableError) as exc:
        await service(never, **kw).transcribe(AUDIO)
    assert exc.value.reason == "not_configured"


@pytest.mark.parametrize(
    ("audio", "reason"),
    [
        (b"ID3 not a wav at all, just an mp3 header and junk", "audio_not_wav"),
        (wav(40.0), "audio_too_large"),  # 40 s of 16 kHz WAV is over the 1 MB default
        (wav(0.1), "audio_too_short"),
        (wav(2.0, channels=2), "audio_unsupported_format"),
    ],
    ids=lambda v: v if isinstance(v, str) else "",
)
async def test_bad_audio_is_refused_before_any_call(audio: bytes, reason: str) -> None:
    redis = FakeRedis()
    with pytest.raises(SttUnavailableError) as exc:
        await service(never, redis=redis).transcribe(audio)
    assert exc.value.reason == reason
    assert redis.n == 0  # bad audio does not even spend the daily budget


async def test_too_long_is_reported_when_size_allows() -> None:
    with pytest.raises(SttUnavailableError) as exc:
        await service(never, voice_max_audio_kb=2048).transcribe(wav(31.0))
    assert exc.value.reason == "audio_too_long"


async def test_daily_cap_fails_closed() -> None:
    svc = service(lambda r: reply("দাগ"), stt_daily_call_cap=1)
    await svc.transcribe(AUDIO)
    with pytest.raises(SttUnavailableError) as exc:
        await svc.transcribe(AUDIO)
    assert exc.value.reason == "daily_cap"


@pytest.mark.parametrize(("redis", "cap"), [(FakeRedis(fail=True), 5), (FakeRedis(), 0)])
async def test_cap_fails_closed_when_redis_is_down_or_cap_is_zero(redis: Any, cap: int) -> None:
    with pytest.raises(SttUnavailableError) as exc:
        await service(never, redis=redis, stt_daily_call_cap=cap).transcribe(AUDIO)
    assert exc.value.reason == "daily_cap"


async def test_no_redis_at_all_fails_closed() -> None:
    s = settings()
    client = AllowListedClient(
        frozenset(s.outbound_allowlist), transport=httpx.MockTransport(never)
    )
    with pytest.raises(SttUnavailableError) as exc:
        await SttService(s, None, client).transcribe(AUDIO)
    assert exc.value.reason == "daily_cap"


async def test_retries_once_on_503_then_gives_up() -> None:
    calls = {"n": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(503)

    with pytest.raises(SttUnavailableError) as exc:
        await service(handler).transcribe(AUDIO)
    assert calls["n"] == 2 and exc.value.reason == "http_503"


async def test_recovers_after_one_timeout() -> None:
    calls = {"n": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ReadTimeout("slow", request=req)
        return reply("দাগ")

    assert (await service(handler).transcribe(AUDIO)).text == "দাগ"
    assert calls["n"] == 2


async def test_auth_error_is_not_retried() -> None:
    calls = {"n": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(401)

    with pytest.raises(SttUnavailableError) as exc:
        await service(handler).transcribe(AUDIO)
    assert calls["n"] == 1 and exc.value.reason == "http_401"


async def test_base_url_outside_allowlist_is_blocked() -> None:
    with pytest.raises(SttUnavailableError):
        await service(never, stt_base_url="https://evil.example/v1").transcribe(AUDIO)


@pytest.mark.parametrize("content", ["", "   ", "```\n```", '""'])
async def test_empty_transcript_is_an_error_not_an_empty_question(content: str) -> None:
    with pytest.raises(SttUnavailableError) as exc:
        await service(lambda r: reply(content)).transcribe(AUDIO)
    assert exc.value.reason == "empty_transcript"


async def test_transcript_and_audio_are_never_logged(monkeypatch: pytest.MonkeyPatch) -> None:
    logged: list[dict[str, Any]] = []
    monkeypatch.setattr(stt_module.log, "info", lambda event, **kw: logged.append(kw))
    monkeypatch.setattr(stt_module.log, "warning", lambda event, **kw: logged.append(kw))
    await service(lambda r: reply("আমার নম্বর ০১৭১২৩৪৫৬৭৮")).transcribe(AUDIO)
    with pytest.raises(SttUnavailableError):
        await service(lambda r: httpx.Response(500)).transcribe(AUDIO)
    dumped = json.dumps(logged, ensure_ascii=False)
    assert "০১৭১২৩৪৫৬৭৮" not in dumped and "llama-key" not in dumped
    assert all(set(kw) <= {"model", "latency_ms", "seconds", "empty", "bangla_ratio", "reason"}
               for kw in logged)  # fmt: skip


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("  ধানের   পাতা \n হলুদ  ", "ধানের পাতা হলুদ"),
        ("```text\nধানের পাতা\n```", "ধানের পাতা"),
        ("“ধানের পাতা”", "ধানের পাতা"),
        ("ক" * 1500, "ক" * 1000),
    ],
)
def test_clean_transcript(raw: str, clean: str) -> None:
    assert clean_transcript(raw) == clean


@pytest.mark.parametrize(
    ("text", "ratio"),
    [
        ("ধানের পাতা", 1.0),
        ("rice leaf", 0.0),
        ("", 0.0),
        ("123 ৫৬", 0.0),
        ("ধান rice", 2 / 6),
    ],  # vowel signs are marks, not letters,
)
def test_bangla_ratio(text: str, ratio: float) -> None:
    assert bangla_ratio(text) == pytest.approx(ratio, abs=0.01)


async def test_aclose_closes_the_client() -> None:
    svc = service(never)
    await svc.aclose()


# --- STT_PROVIDER=fake (plan.md P8 E2E; development/test only) ------------------------------------
async def test_fake_provider_returns_the_fixed_transcript_without_any_call() -> None:
    redis = FakeRedis()
    svc = service(never, redis=redis, stt_provider="fake", llama_api_key="")
    assert svc.configured
    out = await svc.transcribe(AUDIO)
    assert out.text == stt_module.FAKE_TRANSCRIPT and out.model == "fake"
    assert out.seconds == pytest.approx(2.0)
    assert redis.n == 0  # no spend, so no cap use


async def test_fake_provider_still_refuses_bad_audio() -> None:
    svc = service(never, stt_provider="fake")
    with pytest.raises(SttUnavailableError) as exc:
        await svc.transcribe(b"RIFF....not a wav")
    assert exc.value.reason.startswith("audio_")


@pytest.mark.parametrize("mode", ["off", "text_only"])
async def test_fake_provider_is_off_unless_voice_is_live(mode: str) -> None:
    svc = service(never, stt_provider="fake", voice_mode=mode)
    assert not svc.configured
    with pytest.raises(SttUnavailableError):
        await svc.transcribe(AUDIO)
