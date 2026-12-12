"""Voice agent against real Postgres (plan.md P5): request half, `voice_turn` job, purge cron.
Fake STT and LLM; real RLS, encryption, KB, validator and question bank."""

from __future__ import annotations

import asyncio
import os
import uuid
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text

from app.core.authz import Principal
from app.core.clock import utcnow
from app.core.config import Settings
from app.core.errors import AppError
from app.core.tenancy import db_context_for, tenant_for
from app.db.session import make_engine, session_scope, system_scope
from app.jobs import worker
from app.services.llm import LlmUnavailableError
from app.services.scans import ScanService
from app.services.stt import SttUnavailableError, Transcript
from app.services.voice_agent import VoiceAgent
from tests.integration.test_ratelimit_sessions import make_user
from tests.unit.test_voice_agent import FakeLlm, intent

API = os.environ.get("TEST_API_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not API, reason="TEST_API_DATABASE_URL unset"),
]
SECRET = "test-secret-key-0123456789-abcdefghij"
SHA = "a" * 64


class FakeStt:
    def __init__(self, result: Any = None) -> None:
        self.result = result
        self.calls = 0

    async def transcribe(self, wav: bytes) -> Transcript:
        self.calls += 1
        if isinstance(self.result, Exception):
            raise self.result
        return self.result or Transcript("ধানের পাতায় দাগ", 1.0, "muse-spark-1.2", 5, 2.0)


@pytest.fixture
async def engine():
    eng = make_engine(Settings(database_url=API, _env_file=None))  # type: ignore[call-arg]
    yield eng
    await eng.dispose()


def build(engine: Any, llm: FakeLlm | None = None, stt: FakeStt | None = None) -> VoiceAgent:
    llm = llm or FakeLlm()
    settings = Settings(_env_file=None, secret_key=SECRET, voice_retention_days=30)  # type: ignore[call-arg]
    scans = ScanService(engine, llm, 5)  # type: ignore[arg-type]
    return VoiceAgent(engine, settings, llm, stt or FakeStt(), scans)  # type: ignore[arg-type]


def principal(uid: str, role: str = "FARMER") -> Principal:
    return Principal(
        user_id=uid,
        role=role,
        tenant_id=tenant_for(role),
        region_codes=(),
        session_id="s1",
        locale="bn",
        totp_verified=False,
        step_up=False,
    )


async def farmer(engine: Any, consent: bool = False) -> Principal:
    p = principal(await make_user(engine))
    if consent:
        async with session_scope(engine, db_context_for(p.user_id, p.role)) as db:
            await db.execute(
                text(
                    "INSERT INTO consents (tenant_id, user_id, purpose, granted, text_version, "
                    "granted_at) VALUES ('real', CAST(:u AS uuid), 'voice_processing', true, "
                    "'voice-v1', now())"
                ),
                {"u": p.user_id},
            )
    return p


def key() -> str:
    return uuid.uuid4().hex


async def fetch(engine: Any, sql: str, **params: Any) -> list[Any]:
    async with system_scope(engine) as db:
        return list((await db.execute(text(sql), params)).mappings().all())


async def add_scan(
    engine: Any, uid: str, *, disease: str = "rice_blast", band: str = "high"
) -> str:
    async with system_scope(engine) as db:
        return str(
            (
                await db.execute(
                    text(
                        "INSERT INTO scans (tenant_id, user_id, idempotency_key, image_sha256, "
                        "region_code, status, disease, confidence_band) VALUES ('real', "
                        "CAST(:u AS uuid), :k, :sha, 'BD-C', 'diagnosed', :d, :b) RETURNING id"
                    ),
                    {"u": uid, "k": key(), "sha": SHA, "d": disease, "b": band},
                )
            ).scalar_one()
        )


# --- the full loop ------------------------------------------------------------------------------
async def test_text_turn_is_scrubbed_encrypted_then_asked_then_advised(engine) -> None:
    llm = FakeLlm(
        intent=[intent("describe_problem", "brown_spot", "rice_blast")],
        advice=[LlmUnavailableError("timeout"), LlmUnavailableError("timeout")],
    )
    agent = build(engine, llm)
    p = await farmer(engine)
    conv = await agent.create_conversation(p, region_code="BD-C")
    view, created = await agent.submit_turn(
        p, conv["id"], idempotency_key=key(), text_="পাতায় দাগ, আমার নম্বর 01712345678"
    )
    assert created and view["status"] == "queued"
    assert "01712345678" not in view["transcript"] and "[ফোন নম্বর]" in view["transcript"]
    stored = await fetch(
        engine, "SELECT transcript_enc FROM voice_turns WHERE id = :i", i=view["id"]
    )
    assert "পাতায়" not in stored[0]["transcript_enc"]  # encrypted at rest

    assert await agent.process_turn(view["id"]) == "done"
    asked = await agent.get_turn(p, view["id"])
    assert asked["action"] == "ask" and asked["reply"]["question"]["id"] == "spot_shape"
    assert llm.calls[0][1]["transcript"] == view["transcript"]  # the LLM saw only scrubbed text

    answer, _ = await agent.submit_turn(
        p, conv["id"], idempotency_key=key(), answer_option_id="small_round"
    )
    assert await agent.process_turn(answer["id"]) == "done"
    advised = await agent.get_turn(p, answer["id"])
    assert advised["action"] == "advise" and advised["reply"]["disease"] == "brown_spot"
    assert advised["reply"]["advice_source"] == "static_card" and advised["citations"]
    assert advised["citations"][0]["url"]  # citations are expanded to the BRRI source
    conv_row = await fetch(
        engine, "SELECT clarify_count, status FROM voice_conversations WHERE id = :c", c=conv["id"]
    )
    assert dict(conv_row[0]) == {"clarify_count": 1, "status": "open"}


async def test_same_idempotency_key_returns_the_same_turn(engine) -> None:
    agent = build(engine)
    p = await farmer(engine)
    conv = await agent.create_conversation(p, region_code="BD-C")
    k = key()
    first, created1 = await agent.submit_turn(p, conv["id"], idempotency_key=k, text_="দাগ")
    again, created2 = await agent.submit_turn(p, conv["id"], idempotency_key=k, text_="অন্য কথা")
    assert created1 and not created2 and again["id"] == first["id"]
    assert again["transcript"] == "দাগ"


async def test_a_turn_is_processed_only_once(engine) -> None:
    llm = FakeLlm(intent=[intent("other")])
    agent = build(engine, llm)
    p = await farmer(engine)
    conv = await agent.create_conversation(p, region_code="BD-C")
    view, _ = await agent.submit_turn(p, conv["id"], idempotency_key=key(), text_="কিছু একটা")
    assert await agent.process_turn(view["id"]) == "done"
    assert await agent.process_turn(view["id"]) == "skipped"
    assert await agent.process_turn(str(uuid.uuid4())) == "skipped"
    assert await agent.process_turn("not-a-uuid") == "skipped"
    assert len(llm.calls) == 1


async def test_an_unexpected_error_marks_the_turn_failed_not_stuck(engine, monkeypatch) -> None:
    agent = build(engine)
    p = await farmer(engine)
    conv = await agent.create_conversation(p, region_code="BD-C")
    view, _ = await agent.submit_turn(p, conv["id"], idempotency_key=key(), text_="দাগ")

    async def boom(ctx: Any) -> Any:
        raise RuntimeError("secret detail 01712345678")

    monkeypatch.setattr(agent, "decide", boom)
    assert await agent.process_turn(view["id"]) == "failed"
    failed = await agent.get_turn(p, view["id"])
    assert failed["status"] == "failed" and failed["error_code"] == "internal"
    assert failed["reply"] is None


async def test_escalation_closes_the_conversation_for_new_turns(engine) -> None:
    agent = build(engine)
    p = await farmer(engine)
    conv = await agent.create_conversation(p, region_code="BD-C")
    view, _ = await agent.submit_turn(
        p, conv["id"], idempotency_key=key(), text_="পুরো জমি মরে যাচ্ছে"
    )
    await agent.process_turn(view["id"])
    done = await agent.get_turn(p, view["id"])
    assert (done["action"], done["reply"]["reason"]) == ("escalate", "whole_field")
    with pytest.raises(AppError) as exc:
        await agent.submit_turn(p, conv["id"], idempotency_key=key(), text_="আর একটা কথা")
    assert exc.value.code == "conversation_closed"


async def test_photo_on_the_conversation_is_used_on_the_first_turn_only(engine) -> None:
    llm = FakeLlm(
        intent=[intent("other"), intent("other")],
        advice=[LlmUnavailableError("timeout")],
    )
    agent = build(engine, llm)
    p = await farmer(engine)
    scan_id = await add_scan(engine, p.user_id)
    conv = await agent.create_conversation(p, region_code="BD-C", scan_id=scan_id)
    first, _ = await agent.submit_turn(p, conv["id"], idempotency_key=key(), text_="কী হয়েছে?")
    await agent.process_turn(first["id"])
    got = await agent.get_turn(p, first["id"])
    assert (got["action"], got["reply"]["basis"], got["reply"]["disease"]) == (
        "advise",
        "photo",
        "rice_blast",
    )
    second, _ = await agent.submit_turn(p, conv["id"], idempotency_key=key(), text_="আর কিছু?")
    await agent.process_turn(second["id"])
    assert (await agent.get_turn(p, second["id"]))["action"] == "not_sure"


async def test_area_alerts_are_approved_own_division_and_own_tenant_only(engine) -> None:
    disease = "zz_" + "".join(chr(97 + int(c, 16)) for c in uuid.uuid4().hex[:10])
    now = utcnow()
    async with system_scope(engine) as db:
        for status, region, tenant in [
            ("approved", "BD-G", "real"),
            ("draft", "BD-G", "real"),
            ("approved", "BD-H", "real"),
            ("approved", "BD-G", "demo"),
        ]:
            await db.execute(
                text(
                    "INSERT INTO outbreak_alerts (tenant_id, disease, region_code, case_count, "
                    "window_start, window_end, status, decided_at) VALUES (:t, :d, :r, 3, :a, :b, "
                    ":s, :dec)"
                ),
                {"t": tenant, "d": disease, "r": region, "a": now, "b": now, "s": status,
                 "dec": None if status == "draft" else now},
            )  # fmt: skip
    try:
        alerts = await build(engine).area_alerts("real", "BD-G")
        mine = [a for a in alerts if a["disease"] == disease]
        assert [(a["region_code"], a["status"]) for a in mine] == [("BD-G", "approved")]
    finally:
        async with system_scope(engine) as db:
            await db.execute(text("DELETE FROM outbreak_alerts WHERE disease = :d"), {"d": disease})


# --- consent, STT failures, ownership -----------------------------------------------------------
async def test_audio_and_browser_speech_need_voice_consent(engine) -> None:
    stt = FakeStt()
    agent = build(engine, stt=stt)
    p = await farmer(engine)
    conv = await agent.create_conversation(p, region_code="BD-C")
    for kw in ({"audio": b"RIFF...."}, {"text_": "দাগ", "stt_source": "browser"}):
        with pytest.raises(AppError) as exc:
            await agent.submit_turn(p, conv["id"], idempotency_key=key(), **kw)
        assert exc.value.status == 403 and exc.value.code == "consent_required"
    assert stt.calls == 0  # refused before the audio went anywhere
    typed, _ = await agent.submit_turn(p, conv["id"], idempotency_key=key(), text_="দাগ")
    assert typed["input_kind"] == "text"  # typing never needs the voice consent


async def test_audio_with_consent_stores_only_the_transcript(engine) -> None:
    agent = build(engine)
    p = await farmer(engine, consent=True)
    conv = await agent.create_conversation(p, region_code="BD-C")
    view, _ = await agent.submit_turn(p, conv["id"], idempotency_key=key(), audio=b"RIFF....")
    assert view["input_kind"] == "audio" and view["transcript"] == "ধানের পাতায় দাগ"
    row = await fetch(engine, "SELECT * FROM voice_turns WHERE id = :i", i=view["id"])
    assert row[0]["stt_source"] == "server"
    assert not any(isinstance(v, bytes | memoryview) for v in row[0].values())  # no audio column


@pytest.mark.parametrize(
    ("result", "status", "code"),
    [
        (SttUnavailableError("audio_not_wav"), 422, "audio_invalid"),
        (SttUnavailableError("empty_transcript"), 422, "not_understood"),
        (SttUnavailableError("daily_cap"), 503, "stt_unavailable"),
        (SttUnavailableError("http_503"), 503, "stt_unavailable"),
        (Transcript("rice leaf has spots", 0.0, "m", 1, 2.0), 422, "not_understood"),
    ],
)
async def test_stt_problems_are_clear_errors_and_store_nothing(
    engine, result, status, code
) -> None:
    agent = build(engine, stt=FakeStt(result))
    p = await farmer(engine, consent=True)
    conv = await agent.create_conversation(p, region_code="BD-C")
    with pytest.raises(AppError) as exc:
        await agent.submit_turn(p, conv["id"], idempotency_key=key(), audio=b"RIFF....")
    assert (exc.value.status, exc.value.code) == (status, code)
    rows = await fetch(
        engine, "SELECT count(*) AS n FROM voice_turns WHERE conversation_id = :c", c=conv["id"]
    )
    assert rows[0]["n"] == 0


async def test_another_farmer_cannot_see_or_use_a_conversation(engine) -> None:
    agent = build(engine)
    owner, other = await farmer(engine), await farmer(engine)
    conv = await agent.create_conversation(owner, region_code="BD-C")
    view, _ = await agent.submit_turn(owner, conv["id"], idempotency_key=key(), text_="দাগ")
    with pytest.raises(AppError) as exc:
        await agent.get_turn(other, view["id"])
    assert exc.value.status == 404
    with pytest.raises(AppError) as exc:
        await agent.submit_turn(other, conv["id"], idempotency_key=key(), text_="দাগ")
    assert exc.value.status == 404
    owners_scan = await add_scan(engine, owner.user_id)
    with pytest.raises(AppError) as exc:
        await agent.create_conversation(other, region_code="BD-C", scan_id=owners_scan)
    assert exc.value.code == "scan_invalid"
    mine = await agent.create_conversation(other, region_code="BD-C")
    with pytest.raises(AppError) as exc:
        await agent.submit_turn(
            other, mine["id"], idempotency_key=key(), text_="দাগ", scan_id=owners_scan
        )
    assert exc.value.status == 404


@pytest.mark.parametrize("role", ["REVIEWER", "ADMIN"])
async def test_staff_cannot_use_the_voice_agent(engine, role) -> None:
    with pytest.raises(AppError) as exc:
        await build(engine).create_conversation(
            principal(str(uuid.uuid4()), role), region_code="BD-C"
        )
    assert exc.value.status == 403


async def test_bad_region_and_expired_conversation(engine) -> None:
    agent = build(engine)
    p = await farmer(engine)
    with pytest.raises(AppError) as exc:
        await agent.create_conversation(p, region_code="BD-Z")
    assert exc.value.code == "region_invalid"
    with pytest.raises(AppError) as exc:
        await agent.create_conversation(p, region_code="BD-C", scan_id="x' OR 1=1 --")
    assert exc.value.code == "scan_invalid"
    with pytest.raises(AppError) as exc:
        await agent.get_turn(p, "../../etc")
    assert exc.value.status == 404
    conv = await agent.create_conversation(p, region_code="BD-C")
    async with system_scope(engine) as db:
        await db.execute(
            text(
                "UPDATE voice_conversations SET created_at = now() - interval '40 days', "
                "expires_at = now() - interval '1 minute' WHERE id = :c"
            ),
            {"c": conv["id"]},
        )
    with pytest.raises(AppError) as exc:
        await agent.submit_turn(p, conv["id"], idempotency_key=key(), text_="দাগ")
    assert exc.value.status == 404


# --- purge cron and worker functions -------------------------------------------------------------
async def test_purge_deletes_only_expired_conversations_and_fails_stuck_turns(engine) -> None:
    agent = build(engine)
    p = await farmer(engine)
    old = await agent.create_conversation(p, region_code="BD-C")
    fresh = await agent.create_conversation(p, region_code="BD-C")
    old_turn, _ = await agent.submit_turn(p, old["id"], idempotency_key=key(), text_="দাগ")
    stuck, _ = await agent.submit_turn(p, fresh["id"], idempotency_key=key(), text_="দাগ")
    waiting, _ = await agent.submit_turn(p, fresh["id"], idempotency_key=key(), text_="দাগ")
    async with system_scope(engine) as db:
        await db.execute(
            text(
                "UPDATE voice_conversations SET created_at = now() - interval '31 days', "
                "expires_at = now() - interval '1 day' WHERE id = :c"
            ),
            {"c": old["id"]},
        )
        await db.execute(
            text("UPDATE voice_turns SET updated_at = now() - interval '11 minutes' WHERE id = :i"),
            {"i": stuck["id"]},
        )
    deleted, failed = await agent.purge()
    assert deleted >= 1 and failed >= 1
    left = await fetch(
        engine,
        "SELECT id::text AS id, status, error_code FROM voice_turns WHERE id IN (:a, :b, :c)",
        a=old_turn["id"], b=stuck["id"], c=waiting["id"],
    )  # fmt: skip
    by_id = {r["id"]: (r["status"], r["error_code"]) for r in left}
    assert old_turn["id"] not in by_id  # deleted with its conversation
    assert by_id[stuck["id"]] == ("failed", "stuck")
    assert by_id[waiting["id"]] == ("queued", None)  # recent: left alone
    convs = await fetch(
        engine, "SELECT id::text AS id FROM voice_conversations WHERE id IN (:a, :b)",
        a=old["id"], b=fresh["id"],
    )  # fmt: skip
    assert [r["id"] for r in convs] == [fresh["id"]]


class FakeRedis:
    def __init__(self) -> None:
        self.keys: set[str] = set()

    async def set(self, k: str, v: str, nx: bool, ex: int) -> bool:
        if k in self.keys:
            return False
        self.keys.add(k)
        return True


async def test_worker_functions(engine) -> None:
    llm = FakeLlm(intent=[intent("other")])
    agent = build(engine, llm)
    p = await farmer(engine)
    conv = await agent.create_conversation(p, region_code="BD-C")
    view, _ = await agent.submit_turn(p, conv["id"], idempotency_key=key(), text_="কিছু")
    assert await worker.voice_turn({"voice": None}, view["id"]) == "unwired"
    assert await worker.voice_turn({"voice": agent}, view["id"]) == "done"
    redis = FakeRedis()
    assert (await worker.purge_voice({"voice": agent, "redis": redis})).startswith("deleted=")
    assert await worker.purge_voice({"voice": agent, "redis": redis}) == "locked"
    assert await worker.purge_voice({}) == "unwired"


async def test_enqueue_sends_only_the_turn_id() -> None:
    sent: list[tuple[Any, ...]] = []

    class Pool:
        async def enqueue_job(self, name: str, *args: Any, _job_id: str) -> object | None:
            sent.append((name, args, _job_id))
            return None if len(sent) > 1 else object()

    tid = str(uuid.uuid4())
    assert await worker.enqueue_voice_turn(Pool(), tid) is True  # type: ignore[arg-type]
    assert await worker.enqueue_voice_turn(Pool(), tid) is False  # type: ignore[arg-type]
    assert sent[0] == ("voice_turn", (tid,), f"voice_turn:{tid}")


def test_purge_runs_daily_at_3am_dhaka() -> None:
    (job,) = worker.CRON_JOBS
    assert job.hour == {21} and job.minute == {0}  # 21:00 UTC = 03:00 Asia/Dhaka
    assert timedelta(hours=21 + 6) % timedelta(days=1) == timedelta(hours=3)


async def test_ten_parallel_submits_with_one_key_make_one_turn(engine) -> None:
    agent = build(engine)
    p = await farmer(engine)
    conv = await agent.create_conversation(p, region_code="BD-C")
    k = key()
    results = await asyncio.gather(
        *[agent.submit_turn(p, conv["id"], idempotency_key=k, text_="দাগ") for _ in range(10)]
    )
    assert len({view["id"] for view, _ in results}) == 1
    assert sum(created for _, created in results) == 1  # only one caller enqueues the job
    rows = await fetch(
        engine, "SELECT count(*) AS n FROM voice_turns WHERE conversation_id = :c", c=conv["id"]
    )
    assert rows[0]["n"] == 1
