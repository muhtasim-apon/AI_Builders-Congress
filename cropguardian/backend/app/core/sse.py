"""Server-Sent Events helpers (Gantt P6 "progress + SSE + polling fallback"; DECISIONS D-054).

A stream re-reads one row through the caller's own `fetch` (so RLS and ownership checks are the
same as the polling endpoint) and sends an event only when it changed. Limits:
- at most `MAX_STREAMS_PER_USER` open streams per user (Redis counter; Redis down -> refused, the
  phone keeps polling);
- every stream ends after `max_seconds` (the client reconnects or polls);
- a heartbeat comment every `HEARTBEAT_SECONDS` keeps proxies from closing an idle stream;
- an `Origin` header, when the browser sends one, must be one of ours (cookies are SameSite=lax).
The event payload is the same JSON view the polling endpoint returns; nothing else is added.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.errors import AppError
from app.core.logging import get_logger

MAX_STREAMS_PER_USER = 3
SLOT_TTL_SECONDS = 300  # a crashed worker cannot hold a slot for ever
HEARTBEAT_SECONDS = 15.0
HEADERS = {
    "Cache-Control": "no-store",
    "X-Accel-Buffering": "no",  # nginx: do not buffer the stream
    "Connection": "keep-alive",
}
log = get_logger("cg.sse")


def origin_ok(origin: str | None, allowed: Iterable[str]) -> bool:
    """EventSource sends no Origin on a same-origin GET; a present one must be ours."""
    if origin is None:
        return True
    if origin == "null":
        return False
    return origin.rstrip("/").lower() in {a.rstrip("/").lower() for a in allowed if a}


def format_event(event: str, data: Any, event_id: int | None = None) -> str:
    """One SSE frame. `event` is a fixed word; data is compact JSON (no raw newlines)."""
    if not event.isidentifier():
        raise ValueError("bad event name")
    lines = []
    if event_id is not None:
        lines.append(f"id: {event_id}")
    lines.append(f"event: {event}")
    lines.append("data: " + json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    return "\n".join(lines) + "\n\n"


async def acquire_slot(redis: Redis | None, user_id: str, limit: int = MAX_STREAMS_PER_USER) -> str:
    """Reserve one of the user's stream slots BEFORE the response starts, so a refusal is a real
    429/503 and not a broken stream. Returns the key for `release_slot` when the stream ends."""
    if redis is None:
        raise AppError(503, "service_unavailable", "Live updates are off; the app keeps polling.")
    key = f"cg:sse:{user_id}"
    try:
        count = int(await redis.incr(key))
        await redis.expire(key, SLOT_TTL_SECONDS)
    except RedisError as exc:
        raise AppError(503, "service_unavailable", "Live updates are off right now.") from exc
    if count > limit:
        await release_slot(redis, key)
        raise AppError(429, "rate_limited", "Too many live updates open.")
    return key


async def release_slot(redis: Redis, key: str) -> None:
    try:
        await redis.decr(key)
    except RedisError:
        log.warning("sse_slot_not_released")  # the TTL frees it


async def poll_stream(  # noqa: PLR0913
    fetch: Callable[[], Awaitable[dict[str, Any]]],
    is_final: Callable[[dict[str, Any]], bool],
    *,
    event: str = "status",
    max_seconds: float = 90.0,
    interval: float = 1.0,
    heartbeat: float = HEARTBEAT_SECONDS,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> AsyncIterator[str]:
    """Yield an event whenever `fetch()` returns something new; stop at a final state, at
    `max_seconds` (sends `timeout` so the phone falls back to polling), or if `fetch` fails."""
    started = last_beat = clock()
    previous: str | None = None
    seq = 0
    while True:
        try:
            view = await fetch()
        except AppError as exc:
            yield format_event("error", {"code": exc.code})
            return
        encoded = json.dumps(view, sort_keys=True, default=str)
        if encoded != previous:
            previous = encoded
            seq += 1
            yield format_event(event, view, seq)
            last_beat = clock()
        if is_final(view):
            return
        now = clock()
        if now - started >= max_seconds:
            yield format_event("timeout", {"poll": True})
            return
        if now - last_beat >= heartbeat:
            last_beat = now
            yield ": keep-alive\n\n"
        await sleep(interval)
