"""arq worker settings, the jobs, the JOBS_MODE switch and a cron lock helper (spec 5.2, 13).

Jobs: `ping` (smoke), `voice_turn` (one voice-agent turn, job id = turn id so a turn never runs
twice) and the daily `purge_voice` cron (30-day transcript retention, plan.md P5).

JOBS_MODE=inprocess (free hosting): the arq worker runs inside the API lifespan as an asyncio task.
JOBS_MODE=worker: a separate container runs `arq app.jobs.worker.WorkerSettings`.
JOBS_MODE=off: no jobs (tests, local without Redis).
"""

from __future__ import annotations

import asyncio
import os
from typing import Any

from arq import cron
from arq.connections import ArqRedis, RedisSettings
from arq.worker import Worker

from app.core.config import Settings
from app.core.logging import get_logger

_log = get_logger("cg.jobs")
CRON_LOCK_PREFIX = "cg:cronlock:"
PURGE_HOUR_UTC = 21  # 03:00 Asia/Dhaka, the quietest hour


async def ping(_ctx: dict[str, Any]) -> str:
    """Smoke job proving enqueue -> execute works end to end."""
    return "pong"


async def voice_turn(ctx: dict[str, Any], turn_id: str) -> str:
    """Run one voice turn. The agent marks the row done/failed itself and never raises."""
    agent = ctx.get("voice")
    if agent is None:  # voice not wired in this process: leave the row queued for the purge sweep
        _log.warning("voice_turn_unwired")
        return "unwired"
    return str(await agent.process_turn(turn_id))


async def purge_voice(ctx: dict[str, Any]) -> str:
    agent = ctx.get("voice")
    if agent is None:
        return "unwired"
    if not await acquire_cron_lock(ctx["redis"], "purge_voice", ttl_seconds=3600):
        return "locked"
    deleted, stuck = await agent.purge()
    return f"deleted={deleted} stuck={stuck}"


async def enqueue_voice_turn(pool: ArqRedis, turn_id: str) -> bool:
    """Queue a turn. Only the id goes to Redis (never audio or text). False = already queued."""
    job = await pool.enqueue_job("voice_turn", turn_id, _job_id=f"voice_turn:{turn_id}")
    return job is not None


FUNCTIONS = [ping, voice_turn]
CRON_JOBS = [cron(purge_voice, hour={PURGE_HOUR_UTC}, minute={0}, run_at_startup=False)]


async def acquire_cron_lock(redis: Any, name: str, ttl_seconds: int) -> bool:
    """SET NX EX lock so a future second instance cannot double-run a cron job."""
    if ttl_seconds < 1:
        raise ValueError("ttl_seconds must be >= 1")
    return bool(await redis.set(f"{CRON_LOCK_PREFIX}{name}", "1", nx=True, ex=ttl_seconds))


def redis_settings_from_url(url: str) -> RedisSettings:
    return RedisSettings.from_dsn(url)


async def _worker_startup(ctx: dict[str, Any]) -> None:
    """Separate worker container: build its own engine and services for the voice jobs."""
    # imported here: only the worker container needs them, and container imports this module's peers
    from app.db.session import make_engine
    from app.services.container import build_container

    settings = Settings()
    if not settings.database_url:
        return
    ctx["engine"] = make_engine(settings)
    ctx["container"] = build_container(settings, ctx["engine"])
    ctx["voice"] = ctx["container"].voice


async def _worker_shutdown(ctx: dict[str, Any]) -> None:
    if "container" in ctx:
        await ctx["container"].close()
        await ctx["engine"].dispose()


class WorkerSettings:
    """Used by the separate worker container: `arq app.jobs.worker.WorkerSettings`."""

    functions = FUNCTIONS
    cron_jobs = CRON_JOBS
    on_startup = _worker_startup
    on_shutdown = _worker_shutdown
    max_jobs = 5
    job_timeout = 90  # STT is done in the request; intent + advice (+1 retry) stay well under this
    max_tries = 1  # a turn is never re-run: the agent records its own failure
    redis_settings = RedisSettings.from_dsn(os.environ.get("REDIS_URL") or "redis://localhost:6379")


async def start_inprocess_worker(
    settings: Settings, voice: Any = None
) -> asyncio.Task[None] | None:
    """`voice` is the API's VoiceAgent: the in-process worker shares the API's services."""
    if settings.jobs_mode != "inprocess" or not settings.redis_url:
        return None
    worker = Worker(
        functions=FUNCTIONS,
        cron_jobs=CRON_JOBS,
        redis_settings=redis_settings_from_url(settings.redis_url),
        max_jobs=WorkerSettings.max_jobs,
        job_timeout=WorkerSettings.job_timeout,
        max_tries=WorkerSettings.max_tries,
        ctx={"voice": voice},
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
