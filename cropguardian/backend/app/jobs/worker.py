"""arq worker settings, the `ping` job, the JOBS_MODE switch and a cron lock helper (spec 5.2, 13).

Cron: `purge_voice` daily at 03:30 Asia/Dhaka (21:30 UTC) deletes expired voice conversations and
closes stuck turns (DECISIONS D-044). Voice TURNS are not arq jobs: arq stores job arguments in
Redis, and a turn's argument is the farmer's audio.

JOBS_MODE=inprocess (free hosting): the arq worker runs inside the API lifespan as an asyncio task.
JOBS_MODE=worker: a separate container runs `arq app.jobs.worker.WorkerSettings`.
JOBS_MODE=off: no jobs (tests, local without Redis).
"""

from __future__ import annotations

import asyncio
import os
from typing import Any

from arq import cron
from arq.connections import RedisSettings
from arq.worker import Worker

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.db.session import make_engine
from app.services.voice_agent import purge_expired

_log = get_logger("cg.jobs")
CRON_LOCK_PREFIX = "cg:cronlock:"


async def ping(_ctx: dict[str, Any]) -> str:
    """Smoke job proving enqueue -> execute works end to end."""
    return "pong"


async def acquire_cron_lock(redis: Any, name: str, ttl_seconds: int) -> bool:
    """SET NX EX lock so a future second instance cannot double-run a cron job."""
    if ttl_seconds < 1:
        raise ValueError("ttl_seconds must be >= 1")
    return bool(await redis.set(f"{CRON_LOCK_PREFIX}{name}", "1", nx=True, ex=ttl_seconds))


async def purge_voice(ctx: dict[str, Any]) -> str:
    """Daily voice clean-up. Counts only in the result and the log: never words or ids."""
    if not await acquire_cron_lock(ctx["redis"], "purge_voice", PURGE_LOCK_SECONDS):
        return "skipped: another instance holds the lock"
    engine = ctx.get("engine")
    if engine is None:
        _log.warning("voice_purge_no_database")
        return "skipped: no database"
    counts = await purge_expired(engine)
    return f"deleted {counts['conversations_deleted']}, timed out {counts['turns_timed_out']}"


PURGE_LOCK_SECONDS = 3_600
CRON_JOBS = [cron(purge_voice, hour={21}, minute={30}, run_at_startup=False)]


async def _worker_startup(ctx: dict[str, Any]) -> None:
    """Separate worker container: its own database engine for the cron jobs."""
    settings = get_settings()
    ctx["engine"] = make_engine(settings) if settings.database_url else None


async def _worker_shutdown(ctx: dict[str, Any]) -> None:
    if ctx.get("engine") is not None:
        await ctx["engine"].dispose()


def redis_settings_from_url(url: str) -> RedisSettings:
    return RedisSettings.from_dsn(url)


class WorkerSettings:
    """Used by the separate worker container: `arq app.jobs.worker.WorkerSettings`."""

    functions = [ping, purge_voice]  # noqa: RUF012 (arq reads these class attributes)
    cron_jobs = CRON_JOBS
    on_startup = _worker_startup
    on_shutdown = _worker_shutdown
    max_jobs = 5
    job_timeout = 60
    redis_settings = RedisSettings.from_dsn(os.environ.get("REDIS_URL") or "redis://localhost:6379")


async def start_inprocess_worker(
    settings: Settings, engine: Any = None
) -> asyncio.Task[None] | None:
    if settings.jobs_mode != "inprocess" or not settings.redis_url:
        return None
    worker = Worker(
        functions=[ping, purge_voice],
        cron_jobs=CRON_JOBS,
        ctx={"engine": engine},  # the API's own engine: no second pool on the free instance
        redis_settings=redis_settings_from_url(settings.redis_url),
        max_jobs=WorkerSettings.max_jobs,
        handle_signals=False,  # the API process owns signals
    )
    task = asyncio.create_task(worker.async_run(), name="arq-inprocess")
    _log.info("inprocess_worker_started")
    return task


async def stop_inprocess_worker(task: asyncio.Task[None] | None) -> None:
    if task is None:
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    except Exception as exc:  # shutdown must never raise
        _log.warning("inprocess_worker_stop_error", error_type=type(exc).__name__)
