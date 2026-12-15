"""A lost database answers 503 quickly, never 500 (CC-41; found by the P11 restart drill, D-063)."""

from __future__ import annotations

import socket

import asyncpg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from app.core.errors import database_unavailable, install_error_handlers


class DriverError(Exception):
    def __init__(self, sqlstate: str) -> None:
        self.sqlstate = sqlstate


DOWN = [
    ConnectionRefusedError(),
    ConnectionResetError(),
    TimeoutError(),
    socket.gaierror(-3, "Temporary failure in name resolution"),
    PoolTimeoutError(),
    asyncpg.CannotConnectNowError("starting up"),
    asyncpg.TooManyConnectionsError("full"),
    DBAPIError("select", {}, DriverError("57P01")),
    DBAPIError("select", {}, DriverError("08006")),
    DBAPIError("select", {}, Exception("gone"), connection_invalidated=True),
]
OURS = [
    ValueError("bug"),
    KeyError("bug"),
    asyncpg.InvalidPasswordError("wrong"),
    ProgrammingError("select", {}, DriverError("42601")),
    IntegrityError("insert", {}, DriverError("23505")),
    DBAPIError(
        "select", {}, DriverError("57014")
    ),  # statement timeout: a slow query, not an outage
]


@pytest.mark.parametrize("exc", DOWN, ids=lambda e: type(e).__name__)
def test_outages_are_recognised(exc: Exception) -> None:
    assert database_unavailable(exc)


@pytest.mark.parametrize("exc", OURS, ids=lambda e: type(e).__name__)
def test_our_own_faults_stay_500(exc: Exception) -> None:
    assert not database_unavailable(exc)


@pytest.mark.parametrize(("exc", "status"), [(DOWN[0], 503), (DOWN[7], 503), (OURS[0], 500)])
def test_response(exc: Exception, status: int) -> None:
    app = FastAPI()
    install_error_handlers(app)

    @app.get("/x")
    async def x() -> None:
        raise exc

    r = TestClient(app, raise_server_exceptions=False).get("/x")
    assert r.status_code == status and ("retry-after" in r.headers) is (status == 503)
    assert "select" not in r.text and "gone" not in r.text


def test_ping_discards_a_connection_left_mid_operation() -> None:
    from sqlalchemy.ext.asyncio import create_async_engine

    from app.db.session import discard_broken_on_ping

    engine = create_async_engine("postgresql+asyncpg://u:p@127.0.0.1:1/x")  # never connects
    dialect = engine.sync_engine.dialect

    def broken(_: object) -> bool:
        raise asyncpg.InternalClientError("cannot switch to state 15")

    dialect.do_ping = broken  # type: ignore[method-assign]
    discard_broken_on_ping(engine)
    assert dialect.do_ping(object()) is False  # pool reconnects instead of a 500

    def other(_: object) -> bool:
        raise ValueError("a real bug")

    dialect.do_ping = other  # type: ignore[method-assign]
    discard_broken_on_ping(engine)
    with pytest.raises(ValueError, match="real bug"):
        dialect.do_ping(object())
