"""Query counts on list endpoints (Gantt P11 "query-count tests"; DECISIONS D-056).

Each list endpoint must run a FIXED number of SQL statements whatever the number of rows (no N+1),
and stay under a small ceiling. Counted with SQLAlchemy's `before_cursor_execute` on the app's own
engine, so session setup (role + RLS context) is included.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from sqlalchemy import event

from tests.api.identity_support import Api, needs_services, sql
from tests.api.test_alerts_p8_api import SIM, clean_demo, demo  # noqa: F401 (fixture)
from tests.api.test_scans_api import BLAST, leaf_jpeg, stub, upload
from tests.api.test_scans_api import demo as demo_session
from tests.api.test_voice_api import voice_app
from tests.security.test_authz_matrix import staff_browser

pytestmark = [pytest.mark.integration, needs_services]
CEILING = 12  # statements per request, including session + RLS context setup
SCAN_CEILING = 15  # one scan: session, idempotency check, insert, outbreak refresh


@contextmanager
def counting(app: Any) -> Iterator[list[str]]:
    seen: list[str] = []
    engine = app.state.container.engine.sync_engine

    def before(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", before)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", before)


def count(api: Api, app: Any, path: str) -> int:
    with counting(app) as seen:
        r = api.get(path)
        assert r.status_code == 200, r.text
    return len(seen)


@pytest.mark.parametrize(
    ("role", "path"),
    [
        ("DEMO_FARMER", "/api/v1/scans"),
        ("DEMO_FARMER", "/api/v1/alerts"),
        ("DEMO_REVIEWER", "/api/v1/alerts"),
        ("DEMO_FARMER", "/api/v1/me/notifications"),
        ("DEMO_FARMER", "/api/v1/map/summary?days=7"),
        ("DEMO_REVIEWER", "/api/v1/scans-stats"),
    ],
)
def test_list_endpoints_do_not_grow_with_rows(role: str, path: str) -> None:
    with voice_app() as (api, app):
        admin = demo(api, "DEMO_ADMIN")
        user = demo(api, role)
        assert admin.post(f"{SIM}/S1", {"seed": 1}).status_code == 201
        small = count(user, app, path)
        for seed in (2, 3, 4):  # three more runs: more scans and alerts
            assert admin.post(f"{SIM}/S3", {"seed": seed}).status_code == 201
        sql(
            "INSERT INTO notifications (tenant_id, user_id, kind, link_path) "
            "SELECT 'demo', u.id, 'outbreak_alert', '/app/alerts' FROM users u "
            "CROSS JOIN generate_series(1, 5) WHERE u.role = 'DEMO_FARMER'"
        )
        large = count(user, app, path)
        assert small == large, f"{path}: {small} statements with few rows, {large} with many"
        assert large <= CEILING, f"{path}: {large} statements"


def test_admin_kb_lists_run_a_fixed_number_of_statements() -> None:
    with voice_app() as (api, app):
        admin = staff_browser(api.spawn(), "ADMIN", step_up=False)
        for path in ("/api/v1/admin/kb/documents", "/api/v1/admin/kb/gaps"):
            small = count(admin, app, path)
            sql(
                "INSERT INTO audit_log (action, actor_role, tenant_id, object_type, object_id, "
                "after) SELECT 'advice.rejected', 'system', 'real', 'disease', 'zz' || n, "
                """'{"rules": ["V1_shape"]}' FROM generate_series(1, 20) n"""
            )
            assert count(admin, app, path) == small <= CEILING, path


def test_a_scan_runs_the_same_number_of_statements_as_history_grows() -> None:
    started = sql("SELECT clock_timestamp()")[0][0]
    with voice_app() as (api, app):
        stub(api, vision=BLAST)
        me = demo_session(api, "DEMO_FARMER")
        seen = []
        for seed in range(5):
            with counting(app) as statements:
                assert upload(me, leaf_jpeg(seed)).status_code == 201
            seen.append(len(statements))
    sql("DELETE FROM outbreak_alerts WHERE created_at >= %s", (started,))
    # the third report of one disease in a division adds an alert draft; after that: constant
    assert len(set(seen[2:])) == 1, seen
    assert max(seen) <= SCAN_CEILING, seen
