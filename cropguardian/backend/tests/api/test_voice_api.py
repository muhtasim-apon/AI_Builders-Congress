"""Voice agent API over real Postgres + Redis (plan.md P6). STT and LLM are faked; everything else
(auth, CSRF, consent, RLS, rate limits, body limits, the queue and the in-process worker) is real."""

from __future__ import annotations

import struct
import time
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.v1 import voice as voice_api
from app.main import create_app
from app.services.llm import LlmUnavailableError
from app.services.stt import SttService, Transcript
from tests.api.identity_support import (
    ORIGIN,
    Api,
    flush_redis,
    make_settings,
    needs_services,
    register_farmer,
    sql,
)
from tests.unit.test_voice_agent import FakeLlm, intent

pytestmark = needs_services


def wav(seconds: float = 1.0) -> bytes:
    data = b"\x00\x00" * int(16_000 * seconds)
    fmt = struct.pack("<HHIIHH", 1, 1, 16_000, 32_000, 2, 16)
    body = b"WAVE" + b"fmt " + struct.pack("<I", 16) + fmt + b"data" + struct.pack("<I", len(data))
    return b"RIFF" + struct.pack("<I", len(body) + len(data)) + body + data


class FakeStt:
    configured = True

    def __init__(self) -> None:
        self.calls = 0

    async def transcribe(self, audio: bytes) -> Transcript:
        self.calls += 1
        return Transcript("ধানের পাতায় ছোট গোল দাগ", 1.0, "muse-spark-1.2", 5, 1.0)

    async def aclose(self) -> None:
        return None


def start(**over: Any) -> Iterator[Api]:
    flush_redis()
    app = create_app(make_settings(**{"voice_mode": "live", **over}))
    with TestClient(app, base_url=ORIGIN, raise_server_exceptions=False) as client:
        container = app.state.container
        stt = FakeStt()
        container.stt = stt
        container.voice.stt = stt
        api = Api(client)
        api.refresh_csrf()
        api.app = app  # type: ignore[attr-defined]
        yield api


@pytest.fixture
def live() -> Iterator[Api]:
    """VOICE_MODE=live with the real queue and in-process worker (JOBS_MODE=inprocess)."""
    yield from start()


@pytest.fixture
def inline() -> Iterator[Api]:
    """JOBS_MODE=off: the turn is answered inside the request."""
    yield from start(jobs_mode="off")


def script(api: Api, **kw: Any) -> FakeLlm:
    llm = FakeLlm(**kw)
    container = api.app.state.container  # type: ignore[attr-defined]
    container.voice.llm = llm
    container.voice.scans.llm = llm
    return llm


def farmer(api: Api) -> Api:
    other = api.spawn()
    r = other.post("/api/v1/demo/session", {"role": "DEMO_FARMER", "captcha": "bypass"})
    assert r.status_code == 201, r.text
    other.refresh_csrf()
    return other


def real_farmer(api: Api) -> Api:
    """A registered (real-tenant) farmer with their own user id; demo farmers share one user."""
    other = api.spawn()
    register_farmer(other)
    other.refresh_csrf()
    return other


def conversation(api: Api) -> str:
    r = api.post("/api/v1/voice/conversations", {"region_code": "BD-C"})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def turn(  # noqa: PLR0913
    api: Api,
    conv: str,
    *,
    key: str | None = None,
    text: str | None = None,
    audio: tuple[str, bytes, str] | None = None,
    answer: str | None = None,
    csrf: bool = True,
):  # type: ignore[no-untyped-def]
    headers = {"Origin": ORIGIN, "Idempotency-Key": key or uuid.uuid4().hex}
    if csrf:
        headers["X-CSRF-Token"] = api.csrf
    data = {"conversation_id": conv}
    if text is not None:
        data["text"] = text
    if answer is not None:
        data["answer_option_id"] = answer
    files = {"audio": audio} if audio else None
    return api.c._send("post", "/api/v1/voice/turns", data=data, files=files, headers=headers)


def wait_done(api: Api, turn_id: str) -> dict[str, Any]:
    for _ in range(100):
        body = api.get(f"/api/v1/voice/turns/{turn_id}").json()
        if body["status"] in ("done", "failed"):
            return body
        time.sleep(0.05)
    raise AssertionError("turn never finished")


def consent(api: Api, granted: bool = True) -> None:
    r = api.put("/api/v1/voice/consent", {"granted": granted})
    assert r.status_code == 200 and r.json()["granted"] is granted


# --- the conversation over HTTP, through the real queue -------------------------------------------
def test_text_question_then_button_answer_through_the_queue(live: Api) -> None:
    script(
        live,
        intent=[intent("describe_problem", "brown_spot", "rice_blast")],
        advice=[LlmUnavailableError("timeout")],
    )
    f = farmer(live)
    conv = conversation(f)
    r = turn(f, conv, text="পাতায় দাগ পড়েছে, আমার নম্বর ০১৭১২৩৪৫৬৭৮")
    assert r.status_code == 202, r.text
    queued = r.json()
    assert "০১৭১২৩৪৫৬৭৮" not in queued["transcript"]
    asked = wait_done(f, queued["id"])
    assert asked["action"] == "ask" and asked["reply"]["question"]["id"] == "spot_shape"
    advised = wait_done(f, turn(f, conv, answer="small_round").json()["id"])
    assert advised["action"] == "advise" and advised["reply"]["disease"] == "brown_spot"
    assert advised["reply"]["advice_source"] == "static_card" and advised["citations"]
    assert advised["reviewed_by_agronomist"] is False and advised["synthetic"] is True
    whole = f.get(f"/api/v1/voice/conversations/{conv}").json()
    assert [t["action"] for t in whole["turns"]] == ["ask", "advise"]
    assert whole["clarify_count"] == 1


def test_jobs_off_answers_inside_the_request(inline: Api) -> None:
    script(inline, intent=[intent("other")])
    f = farmer(inline)
    r = turn(f, conversation(f), text="কিছু একটা হয়েছে")
    assert r.status_code == 202 and r.json()["status"] == "done"
    assert r.json()["action"] == "not_sure"


def test_same_key_returns_the_same_turn(inline: Api) -> None:
    llm = script(inline, intent=[intent("other")])
    f = farmer(inline)
    conv, key = conversation(f), uuid.uuid4().hex
    first = turn(f, conv, key=key, text="দাগ").json()
    again = turn(f, conv, key=key, text="অন্য কথা").json()
    assert again["id"] == first["id"] and len(llm.calls) == 1


# --- consent and audio ------------------------------------------------------------------------
def test_audio_needs_voice_consent_and_withdrawing_stops_it(inline: Api) -> None:
    script(inline, intent=[intent("other")])
    f = real_farmer(
        inline
    )  # a fresh user: the shared demo farmer may hold consent from other tests
    stt = inline.app.state.container.voice.stt  # type: ignore[attr-defined]
    conv = conversation(f)
    assert f.get("/api/v1/voice/consent").json()["granted"] is False
    assert turn(f, conv, audio=("q.wav", wav(), "audio/wav")).status_code == 403
    assert stt.calls == 0
    consent(f, True)
    r = turn(f, conv, audio=("q.wav", wav(), "audio/wav"))
    assert r.status_code == 202, r.text
    assert r.json()["input_kind"] == "audio" and r.json()["transcript"].startswith("ধানের")
    consent(f, False)
    assert turn(f, conv, audio=("q.wav", wav(), "audio/wav")).status_code == 403
    me = f.get("/api/v1/me").json()["id"]
    actions = sql(
        "SELECT action FROM audit_log WHERE actor_id = %s AND object_id = 'voice_processing' "
        "ORDER BY id",
        (me,),
    )
    assert [a[0] for a in actions] == ["consent.granted", "consent.withdrawn"]


@pytest.mark.parametrize(
    ("audio", "status"),
    [
        (("q.mp3", b"ID3" + b"\x00" * 100, "audio/mpeg"), 415),  # wrong declared type
        (("q.wav", b"ID3" + b"\x00" * 100, "audio/wav"), 415),  # an MP3 renamed to .wav
        (("q.webm", b"\x1aE\xdf\xa3" + b"\x00" * 100, "audio/webm"), 415),
        (("q.wav", wav(3.0), "audio/wav"), 413),  # 96 KB > the 64 KB limit set below
    ],
)
def test_wrong_type_and_oversize_audio_are_refused(audio: Any, status: int) -> None:
    for api in start(jobs_mode="off", voice_max_audio_kb=64):
        f = farmer(api)
        consent(f, True)
        r = turn(f, conversation(f), audio=audio)
        assert r.status_code == status, r.text
        assert api.app.state.container.voice.stt.calls == 0  # type: ignore[attr-defined]


def test_body_over_the_route_limit_is_cut_off_by_the_middleware() -> None:
    for api in start(jobs_mode="off", voice_max_audio_kb=64):
        f = farmer(api)
        consent(f, True)
        r = turn(f, conversation(f), audio=("q.wav", wav(10.0), "audio/wav"))  # 320 KB
        assert r.status_code == 413


# --- authz, kill switch, isolation ------------------------------------------------------------
def test_needs_session_and_csrf_and_is_farmers_only(live: Api) -> None:
    assert live.post("/api/v1/voice/conversations", {"region_code": "BD-C"}).status_code == 401
    f = farmer(live)
    conv = conversation(f)
    assert turn(f, conv, text="দাগ", csrf=False).status_code == 403
    reviewer = live.spawn()
    reviewer.post("/api/v1/demo/session", {"role": "DEMO_REVIEWER", "captcha": "bypass"})
    reviewer.refresh_csrf()
    assert reviewer.get("/api/v1/voice/config").status_code == 403
    assert reviewer.get(f"/api/v1/voice/conversations/{conv}").status_code == 403


def test_voice_off_hides_every_voice_route_but_config() -> None:
    for api in start(voice_mode="off"):
        f = farmer(api)
        assert f.get("/api/v1/voice/config").json()["enabled"] is False
        assert f.post("/api/v1/voice/conversations", {"region_code": "BD-C"}).status_code == 404
        assert f.get("/api/v1/voice/consent").status_code == 200  # consent stays manageable
        assert turn(f, str(uuid.uuid4()), text="দাগ").status_code == 404


def test_text_only_mode_refuses_audio_but_accepts_typing() -> None:
    for api in start(voice_mode="text_only", jobs_mode="off"):
        container = api.app.state.container  # type: ignore[attr-defined]
        real = SttService(container.settings, container.redis)  # the real one: not configured
        container.voice.stt = container.stt = real
        script(api, intent=[intent("other")])
        f = farmer(api)
        consent(f, True)
        conv = conversation(f)
        assert f.get("/api/v1/voice/config").json()["server_stt"] is False
        r = turn(f, conv, audio=("q.wav", wav(), "audio/wav"))
        assert (r.status_code, r.json()["code"]) == (503, "stt_unavailable")
        assert turn(f, conv, text="দাগ").status_code == 202


def test_another_farmer_gets_404_and_delete_removes_everything(inline: Api) -> None:
    script(inline, intent=[intent("other")])
    owner, other = real_farmer(inline), real_farmer(inline)
    conv = conversation(owner)
    t = turn(owner, conv, text="দাগ").json()
    assert other.get(f"/api/v1/voice/conversations/{conv}").status_code == 404
    assert other.get(f"/api/v1/voice/turns/{t['id']}").status_code == 404
    assert turn(other, conv, text="দাগ").status_code == 404
    assert other.delete(f"/api/v1/voice/conversations/{conv}").status_code == 404
    assert owner.delete(f"/api/v1/voice/conversations/{conv}").status_code == 204
    assert owner.get(f"/api/v1/voice/turns/{t['id']}").status_code == 404
    assert sql("SELECT count(*) FROM voice_turns WHERE id = %s", (t["id"],)) == [(0,)]


def test_turn_rate_limit(inline: Api) -> None:
    script(inline, intent=[intent("other")] * 20)
    f = real_farmer(inline)
    # a fresh conversation per turn: a second "not sure" would escalate and close a conversation
    codes = [turn(f, conversation(f), text="দাগ").status_code for _ in range(11)]
    assert codes[:10] == [202] * 10 and codes[10] == 429


# --- help contacts ------------------------------------------------------------------------------
def test_help_contacts_show_only_verified_numbers(live: Api, monkeypatch) -> None:
    f = farmer(live)
    body = f.get("/api/v1/help/contacts?region=BD-C").json()
    assert body["contacts"] == [] and body["guidance"]["bn"]  # nothing verified yet (plan.md D5)
    assert f.get("/api/v1/help/contacts?region=BD-Z").status_code == 422
    data = voice_api.load_help()
    patched = {**data, "contacts": [{**data["contacts"][0], "verified": True}, data["contacts"][1]]}
    monkeypatch.setattr(voice_api, "load_help", lambda: patched)
    shown = f.get("/api/v1/help/contacts?region=BD-C").json()["contacts"]
    assert [c["phone"] for c in shown] == [data["contacts"][0]["phone"]]
    assert "source" not in shown[0] and "verified" not in shown[0]
