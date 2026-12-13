"""The daily voice clean-up job (DECISIONS D-044): runs once across instances, never without a
database, and reports counts only."""

from __future__ import annotations

from typing import Any

import pytest
from structlog.testing import capture_logs

from app.jobs import worker


class FakeRedis:
    def __init__(self) -> None:
        self.keys: dict[str, str] = {}

    async def set(self, key: str, value: str, *, nx: bool, ex: int) -> bool:
        assert nx and ex == worker.PURGE_LOCK_SECONDS
        if key in self.keys:
            return False
        self.keys[key] = value
        return True


@pytest.fixture
def purged(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    calls: list[Any] = []

    async def fake_purge(engine: Any) -> dict[str, int]:
        calls.append(engine)
        return {"conversations_deleted": 3, "turns_timed_out": 1}

    monkeypatch.setattr(worker, "purge_expired", fake_purge)
    return calls


async def test_runs_once_even_with_two_instances(purged: list[Any]) -> None:
    redis = FakeRedis()
    engine = object()
    first = await worker.purge_voice({"redis": redis, "engine": engine})
    second = await worker.purge_voice({"redis": redis, "engine": engine})
    assert first == "deleted 3, timed out 1"
    assert second.startswith("skipped") and purged == [engine]
    assert list(redis.keys) == [f"{worker.CRON_LOCK_PREFIX}purge_voice"]


async def test_without_a_database_it_skips_and_says_so(purged: list[Any]) -> None:
    with capture_logs() as logs:
        out = await worker.purge_voice({"redis": FakeRedis(), "engine": None})
    assert out == "skipped: no database" and purged == []
    assert any(e["event"] == "voice_purge_no_database" for e in logs)


async def test_missing_engine_key_is_the_same_as_none(purged: list[Any]) -> None:
    assert (await worker.purge_voice({"redis": FakeRedis()})).startswith("skipped")


def test_scheduled_daily_at_half_past_three_dhaka() -> None:
    (job,) = worker.CRON_JOBS
    assert job.coroutine is worker.purge_voice
    assert job.hour == {21} and job.minute == {30}  # 21:30 UTC = 03:30 Asia/Dhaka
    assert job.run_at_startup is False
    assert worker.WorkerSettings.cron_jobs == worker.CRON_JOBS
    assert worker.purge_voice in worker.WorkerSettings.functions


async def test_worker_container_makes_and_disposes_its_own_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Engine:
        disposed = False

        async def dispose(self) -> None:
            self.disposed = True

    made = Engine()

    class S:
        database_url = "postgresql+asyncpg://x"

    monkeypatch.setattr(worker, "get_settings", lambda: S())
    monkeypatch.setattr(worker, "make_engine", lambda _s: made)
    ctx: dict[str, Any] = {}
    await worker._worker_startup(ctx)
    assert ctx["engine"] is made
    await worker._worker_shutdown(ctx)
    assert made.disposed
    S.database_url = ""
    empty: dict[str, Any] = {}
    await worker._worker_startup(empty)
    assert empty["engine"] is None
    await worker._worker_shutdown(empty)  # nothing to dispose: no error
