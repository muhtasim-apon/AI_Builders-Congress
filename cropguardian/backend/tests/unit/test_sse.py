"""SSE helpers (D-054): framing, origin rule, slot limits and the polling loop's stop conditions."""

from __future__ import annotations

from typing import Any

import pytest
from redis.exceptions import RedisError

from app.core import sse
from app.core.errors import AppError

OURS = ["https://app.example"]


@pytest.mark.parametrize(
    ("origin", "ok"),
    [
        (None, True),  # same-origin EventSource sends none
        ("https://app.example", True),
        ("https://APP.example/", True),
        ("https://evil.example", False),
        ("null", False),
        ("", False),
    ],
)
def test_origin_rule(origin: str | None, ok: bool) -> None:
    assert sse.origin_ok(origin, OURS) is ok


def test_frames_are_compact_json_with_no_raw_newlines() -> None:
    frame = sse.format_event("status", {"text": "a\nb", "bn": "দাগ"}, 7)
    assert frame == 'id: 7\nevent: status\ndata: {"text":"a\\nb","bn":"দাগ"}\n\n'
    with pytest.raises(ValueError, match="bad event"):
        sse.format_event("bad\nevent", {})


class FakeRedis:
    def __init__(self, start: int = 0, fail: bool = False) -> None:
        self.value = start
        self.fail = fail

    async def incr(self, key: str) -> int:
        if self.fail:
            raise RedisError("down")
        self.value += 1
        return self.value

    async def expire(self, key: str, ttl: int) -> None:
        return None

    async def decr(self, key: str) -> int:
        self.value -= 1
        return self.value


async def test_slots_allow_three_then_refuse_and_give_the_slot_back() -> None:
    redis = FakeRedis()
    keys = [await sse.acquire_slot(redis, "u1") for _ in range(3)]  # type: ignore[arg-type]
    with pytest.raises(AppError) as err:
        await sse.acquire_slot(redis, "u1")  # type: ignore[arg-type]
    assert err.value.status == 429 and redis.value == 3
    await sse.release_slot(redis, keys[0])  # type: ignore[arg-type]
    assert redis.value == 2


@pytest.mark.parametrize("redis", [None, FakeRedis(fail=True)])
async def test_no_redis_means_no_stream_the_phone_polls(redis: Any) -> None:
    with pytest.raises(AppError) as err:
        await sse.acquire_slot(redis, "u1")
    assert err.value.status == 503


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def now(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        self.t += seconds


async def collect(views: list[Any], **kw: Any) -> list[str]:
    clock = Clock()
    feed = iter(views)
    last: list[Any] = [None]

    async def fetch() -> dict[str, Any]:
        item = next(feed, last[0])
        if isinstance(item, Exception):
            raise item
        last[0] = item
        return item  # type: ignore[no-any-return]

    return [
        frame
        async for frame in sse.poll_stream(
            fetch,
            lambda v: v.get("status") in ("done", "failed"),
            clock=clock.now,
            sleep=clock.sleep,
            **kw,
        )
    ]


async def test_sends_only_changes_and_stops_at_a_final_state() -> None:
    frames = await collect(
        [{"status": "queued"}, {"status": "queued"}, {"status": "transcribed"}, {"status": "done"}]
    )
    assert [f.split("\n")[1] for f in frames] == ["event: status"] * 3
    assert '"done"' in frames[-1]


async def test_stops_with_a_timeout_event_so_the_phone_polls() -> None:
    frames = await collect([{"status": "queued"}], max_seconds=5, heartbeat=2)
    assert frames[0].startswith("id: 1\nevent: status")
    assert ": keep-alive\n\n" in frames
    assert frames[-1] == 'event: timeout\ndata: {"poll":true}\n\n'


async def test_a_vanished_row_ends_the_stream_with_its_error_code() -> None:
    frames = await collect([{"status": "queued"}, AppError(404, "not_found")])
    assert frames[-1] == 'event: error\ndata: {"code":"not_found"}\n\n'
