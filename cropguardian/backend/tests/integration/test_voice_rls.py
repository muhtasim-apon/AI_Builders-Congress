"""Real-Postgres tests for migration 0005 (voice conversations + turns, voice_processing consent)."""

import os
import uuid

import psycopg
import pytest
from psycopg import sql

from tests.integration.test_identity_rls import ctx, make_user, system
from tests.integration.test_scans_rls import add_scan

OWNER = os.environ.get("TEST_SUPER_DATABASE_URL")
API = os.environ.get("TEST_API_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not (OWNER and API), reason="database URLs not set"),
]


@pytest.fixture
def api():
    with psycopg.connect(API, autocommit=False) as conn:
        yield conn
        conn.rollback()


def add_conv(cur, uid, tenant="real", scan_id=None, region="BD-C"):
    cur.execute(
        "INSERT INTO voice_conversations (tenant_id, user_id, scan_id, region_code)"
        " VALUES (%s,%s,%s,%s) RETURNING id",
        (tenant, uid, scan_id, region),
    )
    return cur.fetchone()[0]


def add_turn(cur, conv, uid, **cols):
    """Insert a turn; defaults: real tenant, random key, a text turn. Column names are composed
    with sql.Identifier, values are bound parameters."""
    row = {
        "conversation_id": conv,
        "user_id": uid,
        "tenant_id": cols.pop("tenant", "real"),
        "idempotency_key": cols.pop("key", None) or uuid.uuid4().hex,
        "input_kind": cols.pop("kind", "text"),
        "answer_option_id": cols.pop("option", None),
        **cols,
    }
    query = sql.SQL("INSERT INTO voice_turns ({}) VALUES ({}) RETURNING id").format(
        sql.SQL(", ").join(sql.Identifier(k) for k in row),
        sql.SQL(", ").join(sql.Placeholder() for _ in row),
    )
    cur.execute(query, list(row.values()))
    return cur.fetchone()[0]


def savepoint_raises(cur, exc, fn, *args, **kwargs):
    cur.execute("SAVEPOINT s")
    with pytest.raises(exc):
        fn(*args, **kwargs)
    cur.execute("ROLLBACK TO SAVEPOINT s")


def test_new_tables_force_rls_and_api_roles_have_no_grants():
    with psycopg.connect(OWNER) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
            "WHERE relname IN ('voice_conversations','voice_turns') ORDER BY relname"
        )
        assert cur.fetchall() == [("voice_conversations", True, True), ("voice_turns", True, True)]
        cur.execute(
            "SELECT count(*) FROM information_schema.role_table_grants WHERE table_name IN "
            "('voice_conversations','voice_turns') AND grantee IN ('anon','authenticated','PUBLIC')"
        )
        assert cur.fetchone()[0] == 0


def test_farmer_sees_only_own_conversations_and_turns(api):
    with api.cursor() as cur:
        system(cur)
        a, b = make_user(cur), make_user(cur)
        add_turn(cur, add_conv(cur, a), a)
        add_turn(cur, add_conv(cur, b), b)
        ctx(cur, uid=a, role="farmer", tenant="real")
        cur.execute("SELECT user_id::text FROM voice_conversations")
        assert {r[0] for r in cur.fetchall()} == {a}
        cur.execute("SELECT user_id::text FROM voice_turns")
        assert {r[0] for r in cur.fetchall()} == {a}


@pytest.mark.parametrize("role", ["reviewer", "admin"])
def test_staff_cannot_read_conversations(api, role):
    with api.cursor() as cur:
        system(cur)
        a = make_user(cur)
        add_turn(cur, add_conv(cur, a), a)
        ctx(cur, uid=str(uuid.uuid4()), role=role, tenant="real")
        cur.execute("SELECT count(*) FROM voice_conversations")
        assert cur.fetchone()[0] == 0
        cur.execute("SELECT count(*) FROM voice_turns")
        assert cur.fetchone()[0] == 0


def test_demo_tenant_cannot_see_real_rows(api):
    with api.cursor() as cur:
        system(cur)
        a = make_user(cur)
        add_conv(cur, a)
        ctx(cur, uid=a, role="farmer", tenant="demo")  # same id, wrong tenant
        cur.execute("SELECT count(*) FROM voice_conversations")
        assert cur.fetchone()[0] == 0


def test_farmer_cannot_create_for_someone_else_or_other_tenant(api):
    with api.cursor() as cur:
        system(cur)
        a, b = make_user(cur), make_user(cur)
        ctx(cur, uid=a, role="farmer", tenant="real")
        savepoint_raises(cur, psycopg.errors.InsufficientPrivilege, add_conv, cur, b)
        savepoint_raises(cur, psycopg.errors.InsufficientPrivilege, add_conv, cur, a, tenant="demo")


def test_farmer_cannot_link_someone_elses_scan(api):
    with api.cursor() as cur:
        system(cur)
        a, b = make_user(cur), make_user(cur)
        their_scan = add_scan(cur, b)
        my_scan = add_scan(cur, a)
        ctx(cur, uid=a, role="farmer", tenant="real")
        savepoint_raises(
            cur, psycopg.errors.InsufficientPrivilege, add_conv, cur, a, scan_id=their_scan
        )
        conv = add_conv(cur, a, scan_id=my_scan)
        savepoint_raises(
            cur, psycopg.errors.InsufficientPrivilege, add_turn, cur, conv, a, scan_id=their_scan
        )
        assert add_turn(cur, conv, a, scan_id=my_scan)


def test_turn_cannot_join_another_users_conversation_even_as_system(api):
    with api.cursor() as cur:
        system(cur)
        a, b = make_user(cur), make_user(cur)
        conv_b = add_conv(cur, b)
        savepoint_raises(cur, psycopg.errors.ForeignKeyViolation, add_turn, cur, conv_b, a)
        ctx(cur, uid=a, role="farmer", tenant="real")
        savepoint_raises(cur, psycopg.errors.ForeignKeyViolation, add_turn, cur, conv_b, a)


def test_idempotency_key_is_unique_per_user(api):
    with api.cursor() as cur:
        system(cur)
        a, b = make_user(cur), make_user(cur)
        conv_a, conv_b = add_conv(cur, a), add_conv(cur, b)
        add_turn(cur, conv_a, a, key="same-key-123")
        savepoint_raises(
            cur, psycopg.errors.UniqueViolation, add_turn, cur, conv_a, a, key="same-key-123"
        )
        assert add_turn(cur, conv_b, b, key="same-key-123")  # another user may reuse it


def test_only_system_updates_but_farmer_deletes_own_with_cascade(api):
    with api.cursor() as cur:
        system(cur)
        a, b = make_user(cur), make_user(cur)
        conv_a = add_conv(cur, a)
        turn_a = add_turn(cur, conv_a, a)
        conv_b = add_conv(cur, b)
        ctx(cur, uid=a, role="farmer", tenant="real")
        cur.execute("UPDATE voice_turns SET status='processing' WHERE id=%s", (turn_a,))
        assert cur.rowcount == 0
        cur.execute("UPDATE voice_conversations SET status='closed' WHERE id=%s", (conv_a,))
        assert cur.rowcount == 0
        cur.execute("DELETE FROM voice_conversations WHERE id=%s", (conv_b,))
        assert cur.rowcount == 0
        cur.execute("DELETE FROM voice_conversations WHERE id=%s", (conv_a,))
        assert cur.rowcount == 1
        system(cur)
        cur.execute("SELECT count(*) FROM voice_turns WHERE id=%s", (turn_a,))
        assert cur.fetchone()[0] == 0
        cur.execute("SELECT count(*) FROM voice_conversations WHERE id=%s", (conv_b,))
        assert cur.fetchone()[0] == 1


@pytest.mark.parametrize(
    "action", ["ask", "advise", "not_sure", "escalate", "out_of_scope", "area_alerts"]
)
def test_every_policy_action_is_storable(api, action):
    from app.domain.voice_policy import ACTIONS

    assert action in ACTIONS  # the DB CHECK and the policy must list the same actions
    with api.cursor() as cur:
        system(cur)
        a = make_user(cur)
        turn = add_turn(cur, add_conv(cur, a), a)
        cur.execute("UPDATE voice_turns SET status='done', action=%s WHERE id=%s", (action, turn))
        assert cur.rowcount == 1


def test_db_and_policy_list_the_same_actions():
    from app.domain.voice_policy import ACTIONS

    with psycopg.connect(OWNER) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid='voice_turns'::regclass AND pg_get_constraintdef(oid) LIKE '%action%'"
        )
        definition = " ".join(r[0] for r in cur.fetchall())
    for action in ACTIONS:
        assert f"'{action}'" in definition


def test_system_can_update_turn_state(api):
    with api.cursor() as cur:
        system(cur)
        a = make_user(cur)
        turn = add_turn(cur, add_conv(cur, a), a)
        cur.execute("UPDATE voice_turns SET status='done', action='advise' WHERE id=%s", (turn,))
        assert cur.rowcount == 1


@pytest.mark.parametrize(
    ("cols", "kind", "option"),
    [
        ({"status": "done"}, "text", None),  # done without an action
        ({"status": "failed"}, "text", None),  # failed without an error code
        ({}, "answer", None),  # answer without an option
        ({}, "text", "opt_a"),  # option on a non-answer turn
        ({}, "spoken", None),  # unknown input kind
        ({"action": "send_alert"}, "text", None),  # tool the agent must never have
        ({"stt_confidence": 1.5}, "audio", None),
        ({"image_sha256": "not-a-hash"}, "text", None),
        ({"error_code": "Bad Code!"}, "text", None),
        ({"question_id": "../etc"}, "text", None),
    ],
)
def test_bad_turn_values_rejected(api, cols, kind, option):
    with api.cursor() as cur:
        system(cur)
        a = make_user(cur)
        conv = add_conv(cur, a)
        with pytest.raises(psycopg.errors.CheckViolation):
            add_turn(cur, conv, a, kind=kind, option=option, **cols)


@pytest.mark.parametrize("region", ["23.81,90.41", "BD-Z", ""])
def test_conversation_region_must_be_a_division_code(api, region):
    with api.cursor() as cur:
        system(cur)
        a = make_user(cur)
        with pytest.raises(psycopg.errors.CheckViolation):
            add_conv(cur, a, region=region)  # exact coordinates can never be stored


def test_clarify_budget_and_expiry_defaults(api):
    with api.cursor() as cur:
        system(cur)
        a = make_user(cur)
        conv = add_conv(cur, a)
        cur.execute("SELECT expires_at - created_at FROM voice_conversations WHERE id=%s", (conv,))
        assert cur.fetchone()[0].days == 30
        cur.execute("SAVEPOINT s")
        with pytest.raises(psycopg.errors.CheckViolation):
            cur.execute("UPDATE voice_conversations SET clarify_count=3 WHERE id=%s", (conv,))
        cur.execute("ROLLBACK TO SAVEPOINT s")


def test_deleting_the_user_deletes_conversations_and_turns():
    with psycopg.connect(OWNER, autocommit=False) as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO users (tenant_id, role, phone_e164, display_name, status) VALUES "
            "('real','FARMER',%s,'Test','ACTIVE') RETURNING id::text",
            (f"+88018{uuid.uuid4().int % 10**8:08d}",),
        )
        uid = cur.fetchone()[0]
        conv = add_conv(cur, uid)
        add_turn(cur, conv, uid)
        cur.execute("DELETE FROM users WHERE id=%s", (uid,))
        cur.execute("SELECT count(*) FROM voice_turns WHERE user_id=%s", (uid,))
        assert cur.fetchone()[0] == 0
        cur.execute("SELECT count(*) FROM voice_conversations WHERE user_id=%s", (uid,))
        assert cur.fetchone()[0] == 0
        conn.rollback()


def test_consents_accept_voice_processing_and_reject_unknown(api):
    with api.cursor() as cur:
        system(cur)
        a = make_user(cur)
        cur.execute(
            "INSERT INTO consents (tenant_id, user_id, purpose, granted, text_version) "
            "VALUES ('real',%s,'voice_processing',true,'voice-v1')",
            (a,),
        )
        with pytest.raises(psycopg.errors.CheckViolation):
            cur.execute(
                "INSERT INTO consents (tenant_id, user_id, purpose, granted, text_version) "
                "VALUES ('real',%s,'record_everything',true,'voice-v1')",
                (a,),
            )
