"""Body-size limits per route (spec 16.3): 1 MiB by default, larger only where an upload is
expected, and a larger limit never leaks to a route that merely looks similar."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from app.core.middleware import BodySizeLimitMiddleware
from app.main import VOICE_TURN_PATH

TURN = "/api/v1/voice/conversations/0192f3a4-5b6c-7d8e-9f00-112233445566/turns"


SEEN: list[int] = []


async def ok_app(scope: Any, receive: Any, send: Any) -> None:
    got = 0
    while True:
        message = await receive()
        got += len(message.get("body", b""))
        if not message.get("more_body"):
            break
    SEEN.append(got)
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"ok"})


def limiter() -> BodySizeLimitMiddleware:
    return BodySizeLimitMiddleware(
        ok_app,
        max_bytes=100,
        overrides={"/api/v1/scans": 1_000},
        pattern_overrides=((VOICE_TURN_PATH, 2_000),),
    )


def run(path: str, size: int, *, declare: bool = True) -> int:
    sent: list[dict[str, Any]] = []
    body = [{"type": "http.request", "body": b"x" * size, "more_body": False}]

    async def receive() -> dict[str, Any]:
        return body.pop(0) if body else {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    headers = [(b"content-length", str(size).encode())] if declare else []
    scope = {"type": "http", "path": path, "headers": headers, "state": {}}
    asyncio.run(limiter()(scope, receive, send))
    return next(m["status"] for m in sent if m["type"] == "http.response.start")


@pytest.mark.parametrize(
    ("path", "limit"),
    [
        ("/api/v1/auth/login", 100),
        ("/api/v1/scans", 1_000),
        (TURN, 2_000),
        (
            TURN.upper()
            .replace("/API/V1/VOICE/CONVERSATIONS/", "/api/v1/voice/conversations/")
            .replace("/TURNS", "/turns"),
            2_000,
        ),  # fmt: skip
        ("/api/v1/scans/extra", 100),  # exact path only
        (TURN + "/x", 100),  # whole-path match only
        ("/x" + TURN, 100),
        ("/api/v1/voice/conversations/not-a-uuid-at-all-but-36-chars-long!/turns", 100),
        ("/api/v1/voice/conversations", 100),
    ],
)
def test_limit_for_each_route(path: str, limit: int) -> None:
    assert limiter().limit_for(path) == limit


@pytest.mark.security
def test_declared_size_over_the_route_limit_is_413() -> None:
    assert run(TURN, 2_000) == 200
    assert run(TURN, 2_001) == 413
    assert run("/api/v1/auth/login", 100) == 200
    assert run("/api/v1/auth/login", 101) == 413


@pytest.mark.security
@pytest.mark.parametrize(("path", "limit"), [(TURN, 2_000), ("/api/v1/auth/login", 100)])
def test_undeclared_body_is_cut_at_the_route_limit(path: str, limit: int) -> None:
    """Without Content-Length the handler never receives more than the limit (it then rejects
    the cut-off multipart body itself)."""
    SEEN.clear()
    run(path, limit * 3, declare=False)
    assert SEEN == [0]  # the over-limit chunk is replaced by an empty, final one
    SEEN.clear()
    run(path, limit, declare=False)
    assert SEEN[0] == limit and len(SEEN) == 1


def test_bad_content_length_is_refused() -> None:
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    scope = {"type": "http", "path": TURN, "headers": [(b"content-length", b"lots")], "state": {}}
    asyncio.run(limiter()(scope, receive, send))
    assert sent[0]["status"] == 413
