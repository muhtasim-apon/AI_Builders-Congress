"""A lost database answers 503 quickly, never 500 (CC-41; found by the P11 restart drill, D-063)."""

from __future__ import annotations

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


@pytest.mark.parametrize(("exc", "status"), [(DOWN[0], 503), (DOWN[6], 503), (OURS[0], 500)])
def test_response(exc: Exception, status: int) -> None:
    app = FastAPI()
    install_error_handlers(app)

    @app.get("/x")
    async def x() -> None:
        raise exc

    r = TestClient(app, raise_server_exceptions=False).get("/x")
    assert r.status_code == status and ("retry-after" in r.headers) is (status == 503)
    assert "select" not in r.text and "gone" not in r.text
