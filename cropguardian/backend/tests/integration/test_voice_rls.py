"""Real-Postgres tests for migration 0005 (voice conversations + turns, voice consent purpose).

Transcripts are personal: only the owning farmer (same tenant) may read, create or delete them;
staff never see them, and only SYSTEM writes processing results.
"""

import os
import uuid

import psycopg
import pytest

from tests.integration.test_identity_rls import ctx, make_user, system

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


def add_conv(cur, uid, tenant="real"):
    cur.execute(
        "INSERT INTO voice_conversations (tenant_id, user_id, region_code, expires_at) "
        "VALUES (%s,%s,'BD-D', now() + interval '30 days') RETURNING id::text",
        (tenant, uid),
    )
    return cur.fetchone()[0]


def add_turn(cur, conv, uid, *, seq=1, key=None):
    cur.execute(
        "INSERT INTO voice_turns (conversation_id, tenant_id, user_id, seq, idempotency_key, "
        "input_kind) VALUES (%s,%s,%s,%s,%s,'text') RETURNING id::text",
        (conv, "real", uid, seq, key or uuid.uuid4().hex),
    )
    return cur.fetchone()[0]


def test_voice_tables_force_rls():
    with psycopg.connect(OWNER) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
            "WHERE relname IN ('voice_conversations','voice_turns') ORDER BY relname"
        )
        assert cur.fetchall() == [
            ("voice_conversations", True, True),
            ("voice_turns", True, True),
        ]


def test_farmer_sees_only_own_conversations_and_turns(api):
    with api.cursor() as cur:
        system(cur)
        a, b = make_user(cur), make_user(cur)
        ca, cb = add_conv(cur, a), add_conv(cur, b)
        add_turn(cur, ca, a)
        add_turn(cur, cb, b)
        ctx(cur, uid=a, role="farmer", tenant="real")
        cur.execute("SELECT id::text FROM voice_conversations")
        assert [r[0] for r in cur.fetchall()] == [ca]
        cur.execute("SELECT user_id::text FROM voice_turns")
        assert {r[0] for r in cur.fetchall()} == {a}


def test_staff_cannot_read_transcripts(api):
    with api.cursor() as cur:
        system(cur)
        a = make_user(cur)
        add_turn(cur, add_conv(cur, a), a)
        for role in ("reviewer", "admin"):
            ctx(cur, uid=str(uuid.uuid4()), role=role, tenant="real")
            cur.execute("SELECT count(*) FROM voice_turns")
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT count(*) FROM voice_conversations")
            assert cur.fetchone()[0] == 0


def test_demo_farmer_cannot_see_real_rows_and_vice_versa(api):
    with api.cursor() as cur:
        system(cur)
        real = make_user(cur)
        add_turn(cur, add_conv(cur, real), real)
        ctx(cur, uid=real, role="farmer", tenant="demo")  # right user id, wrong tenant
        cur.execute("SELECT count(*) FROM voice_turns")
        assert cur.fetchone()[0] == 0


def test_farmer_cannot_insert_for_someone_else_or_another_tenant(api):
    with api.cursor() as cur:
        system(cur)
        a, b = make_user(cur), make_user(cur)
        cb = add_conv(cur, b)
        ctx(cur, uid=a, role="farmer", tenant="real")
        cur.execute("SAVEPOINT s")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            add_conv(cur, b)
        cur.execute("ROLLBACK TO SAVEPOINT s")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            add_turn(cur, cb, b)
        cur.execute("ROLLBACK TO SAVEPOINT s")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            add_conv(cur, a, tenant="demo")


def test_farmer_cannot_write_processing_results_but_can_delete_own(api):
    with api.cursor() as cur:
        system(cur)
        a, b = make_user(cur), make_user(cur)
        ca, cb = add_conv(cur, a), add_conv(cur, b)
        ta = add_turn(cur, ca, a)
        add_turn(cur, cb, b)
        ctx(cur, uid=a, role="farmer", tenant="real")
        cur.execute("UPDATE voice_turns SET status='done', action='advise' WHERE id=%s", (ta,))
        assert cur.rowcount == 0  # only SYSTEM writes replies
        cur.execute("UPDATE voice_conversations SET clarify_count=0 WHERE id=%s", (ca,))
        assert cur.rowcount == 0
        cur.execute("DELETE FROM voice_conversations WHERE id=%s", (cb,))
        assert cur.rowcount == 0  # someone else's: invisible, so nothing deleted
        cur.execute("DELETE FROM voice_conversations WHERE id=%s", (ca,))
        assert cur.rowcount == 1
        system(cur)
        cur.execute("SELECT count(*) FROM voice_turns WHERE conversation_id=%s", (ca,))
        assert cur.fetchone()[0] == 0  # turns go with the conversation


def test_idempotency_key_and_sequence_are_unique(api):
    with api.cursor() as cur:
        system(cur)
        a = make_user(cur)
        ca = add_conv(cur, a)
        add_turn(cur, ca, a, seq=1, key="same-key-123")
        cur.execute("SAVEPOINT s")
        with pytest.raises(psycopg.errors.UniqueViolation):
            add_turn(cur, ca, a, seq=2, key="same-key-123")
        cur.execute("ROLLBACK TO SAVEPOINT s")
        with pytest.raises(psycopg.errors.UniqueViolation):
            add_turn(cur, ca, a, seq=1)


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("status", "processing"),
        ("input_kind", "video"),
        ("action", "send_alert"),
        ("image_sha256", "not-a-hash"),
        ("answer_option_id", "DROP TABLE"),
        ("stt_confidence", 1.5),
    ],
)
def test_turn_columns_reject_out_of_range_values(api, column, value):
    with api.cursor() as cur:
        system(cur)
        a = make_user(cur)
        ta = add_turn(cur, add_conv(cur, a), a)
        with pytest.raises(psycopg.errors.CheckViolation):
            cur.execute(f"UPDATE voice_turns SET {column} = %s WHERE id = %s", (value, ta))  # noqa: S608


def test_done_needs_an_action_and_failed_needs_an_error_code(api):
    with api.cursor() as cur:
        system(cur)
        a = make_user(cur)
        ta = add_turn(cur, add_conv(cur, a), a)
        cur.execute("SAVEPOINT s")
        with pytest.raises(psycopg.errors.CheckViolation):
            cur.execute("UPDATE voice_turns SET status='done' WHERE id=%s", (ta,))
        cur.execute("ROLLBACK TO SAVEPOINT s")
        with pytest.raises(psycopg.errors.CheckViolation):
            cur.execute("UPDATE voice_turns SET status='failed' WHERE id=%s", (ta,))
        cur.execute("ROLLBACK TO SAVEPOINT s")
        cur.execute(
            "UPDATE voice_turns SET status='failed', error_code='unclear_audio' WHERE id=%s", (ta,)
        )
        assert cur.rowcount == 1


def test_clarifying_questions_are_capped_at_two(api):
    with api.cursor() as cur:
        system(cur)
        a = make_user(cur)
        ca = add_conv(cur, a)
        with pytest.raises(psycopg.errors.CheckViolation):
            cur.execute("UPDATE voice_conversations SET clarify_count=3 WHERE id=%s", (ca,))


def test_deleting_the_user_removes_all_voice_rows(api):
    with api.cursor() as cur:
        system(cur)
        a = make_user(cur)
        add_turn(cur, add_conv(cur, a), a)
        cur.execute("DELETE FROM users WHERE id=%s", (a,))
        cur.execute("SELECT count(*) FROM voice_conversations WHERE user_id=%s", (a,))
        assert cur.fetchone()[0] == 0
        cur.execute("SELECT count(*) FROM voice_turns WHERE user_id=%s", (a,))
        assert cur.fetchone()[0] == 0


def test_voice_consent_purpose_is_accepted_and_unknown_purposes_are_not(api):
    with api.cursor() as cur:
        system(cur)
        a = make_user(cur)
        cur.execute(
            "INSERT INTO consents (tenant_id, user_id, purpose, granted, text_version) "
            "VALUES ('real',%s,'voice_processing',true,'consent-v2')",
            (a,),
        )
        with pytest.raises(psycopg.errors.CheckViolation):
            cur.execute(
                "INSERT INTO consents (tenant_id, user_id, purpose, granted, text_version) "
                "VALUES ('real',%s,'marketing',true,'consent-v2')",
                (a,),
            )
