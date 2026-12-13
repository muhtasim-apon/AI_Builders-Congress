"""Temporary phone-verification skip (DECISIONS D-043) through the real app, Postgres and Redis.

While the SMS gateway is not approved, PHONE_VERIFICATION=skip lets a PENDING farmer finish sign-up
with the right password. These tests pin the limits: only farmers, only with the right password,
only before the expiry, and every such account stays marked (phone_verified_at NULL).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.security import hash_password
from app.main import create_app
from tests.api.identity_support import (
    ORIGIN,
    STAFF_PW,
    STRONG,
    Api,
    flush_redis,
    local_phone,
    make_settings,
    needs_services,
    new_phone,
    sql,
)

pytestmark = [pytest.mark.integration, pytest.mark.security, needs_services]

REGISTER = "/api/v1/auth/register/farmer"
LOGIN = "/api/v1/auth/login"


@contextmanager
def client(**over: object) -> Iterator[Api]:
    flush_redis()
    app = create_app(make_settings(**over))
    with TestClient(app, base_url=ORIGIN, raise_server_exceptions=False) as test_client:

        async def no_sleep(_seconds: float) -> None:
            return None

        app.state.container.auth.sleep = no_sleep
        api = Api(test_client)
        api.refresh_csrf()
        yield api


def skip_for(hours: float) -> dict[str, object]:
    return {
        "phone_verification": "skip",
        "phone_verification_skip_until": datetime.now(UTC) + timedelta(hours=hours),
    }


def register(api: Api, phone: str, password: str = STRONG):  # type: ignore[no-untyped-def]
    api.c.post("/api/v1/__test__/reset-limits")
    return api.post(
        REGISTER,
        {
            "phone": local_phone(phone), "password": password, "display_name": "Rahima",
            "locale": "bn", "accept_service": True,
        },
    )  # fmt: skip


def account(phone: str) -> tuple[str, str, object]:
    rows = sql(
        "SELECT id::text, status, phone_verified_at FROM users WHERE phone_e164 = %s", (phone,)
    )
    assert len(rows) == 1
    return rows[0]


def skip_events(user_id: str) -> int:
    rows = sql(
        "SELECT count(*) FROM audit_log WHERE action = 'auth.phone_verification_skipped' "
        "AND actor_id = %s",
        (user_id,),
    )
    return int(rows[0][0])


def test_skip_lets_a_new_farmer_in_without_a_code_and_marks_the_account():
    with client(**skip_for(hours=2)) as api:
        phone = new_phone()
        reply = register(api, phone)
        assert reply.status_code == 202 and reply.json() == {"status": "verification_skipped"}
        user_id, status, verified_at = account(phone)
        assert status == "PENDING" and verified_at is None  # nothing changes until a real login

        ok = api.post(LOGIN, {"identifier": local_phone(phone), "password": STRONG})
        assert ok.status_code == 200, ok.text
        assert ok.json()["next"] == "home"
        me = api.get("/api/v1/me")
        assert me.status_code == 200 and me.json()["status"] == "ACTIVE"
        _, status, verified_at = account(phone)
        assert status == "ACTIVE"
        assert verified_at is None  # never claims the phone was confirmed
        assert skip_events(user_id) == 1

        # signing in again is an ordinary login: no second skip event
        api.post("/api/v1/auth/logout")
        api.refresh_csrf()
        again = api.post(LOGIN, {"identifier": phone, "password": STRONG})
        assert again.status_code == 200
        assert skip_events(user_id) == 1


def test_wrong_password_never_activates_a_pending_farmer():
    with client(**skip_for(hours=2)) as api:
        phone = new_phone()
        assert register(api, phone).status_code == 202
        wrong = api.post(LOGIN, {"identifier": phone, "password": "wrong-password-1"})
        assert wrong.status_code == 401 and wrong.json()["code"] == "invalid_credentials"
        user_id, status, _ = account(phone)
        assert status == "PENDING"
        assert skip_events(user_id) == 0
        assert api.get("/api/v1/me").status_code == 401


def test_registering_a_pending_number_again_replaces_the_old_password():
    with client(**skip_for(hours=2)) as api:
        phone = new_phone()
        assert register(api, phone, password="first-forgotten-meadow-41").status_code == 202
        assert register(api, phone, password=STRONG).status_code == 202
        user_id, status, _ = account(phone)  # still exactly one row
        assert status == "PENDING"
        old = api.post(LOGIN, {"identifier": phone, "password": "first-forgotten-meadow-41"})
        assert old.status_code == 401
        new = api.post(LOGIN, {"identifier": phone, "password": STRONG})
        assert new.status_code == 200, new.text
        rows = sql(
            "SELECT count(*) FROM audit_log WHERE action = 'auth.register_repeated' "
            "AND actor_id = %s",
            (user_id,),
        )
        assert int(rows[0][0]) == 1


def test_register_reply_is_the_same_for_new_pending_and_active_numbers():
    with client(**skip_for(hours=2)) as api:
        phone = new_phone()
        first = register(api, phone)
        pending_again = register(api, phone)
        api.post(LOGIN, {"identifier": phone, "password": STRONG})  # now ACTIVE
        api.post("/api/v1/auth/logout")
        api.refresh_csrf()
        active_again = register(api, phone, password="another-river-lantern-88")
        assert first.status_code == pending_again.status_code == active_again.status_code == 202
        assert first.json() == pending_again.json() == active_again.json()
        # an existing account is never altered by a second registration
        still = api.post(LOGIN, {"identifier": phone, "password": STRONG})
        assert still.status_code == 200


def test_an_expired_skip_behaves_exactly_like_sms_confirmation():
    with client(**skip_for(hours=-1)) as api:
        phone = new_phone()
        reply = register(api, phone)
        assert reply.status_code == 202 and reply.json() == {"status": "otp_sent"}
        denied = api.post(LOGIN, {"identifier": phone, "password": STRONG})
        assert denied.status_code == 403 and denied.json()["code"] == "verification_required"
        user_id, status, _ = account(phone)
        assert status == "PENDING" and skip_events(user_id) == 0


def test_skip_switched_off_keeps_the_code_requirement():
    with client() as api:  # default: phone_verification = "sms"
        phone = new_phone()
        reply = register(api, phone)
        assert reply.json() == {"status": "otp_sent"}
        denied = api.post(LOGIN, {"identifier": phone, "password": STRONG})
        assert denied.status_code == 403 and denied.json()["code"] == "verification_required"
        # the normal path still works: confirm the code, then sign in
        code = api.sms_code(phone)
        assert (
            api.post("/api/v1/auth/otp/verify", {"phone": phone, "code": code}).status_code == 200
        )
        _, status, verified_at = account(phone)
        assert status == "ACTIVE" and verified_at is not None


def test_skip_never_activates_pending_staff():
    with client(**skip_for(hours=2)) as api:
        uid = str(uuid.uuid4())
        email = f"pending-{uid[:8]}@example.org"
        sql(
            "INSERT INTO users (id, tenant_id, role, email, display_name, password_hash, status, "
            "region_codes) VALUES (%s,'real','REVIEWER',%s,'Pending Staff',%s,'PENDING',"
            "ARRAY['D1'])",
            (uid, email, hash_password(STAFF_PW)),
        )
        denied = api.post(LOGIN, {"identifier": email, "password": STAFF_PW})
        assert denied.status_code == 403 and denied.json()["code"] == "verification_required"
        assert sql("SELECT status FROM users WHERE id = %s::uuid", (uid,))[0][0] == "PENDING"
        assert skip_events(uid) == 0
