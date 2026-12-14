"""Admin KB endpoints through the real app (Gantt 22 Oct; CC-44; D-061)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.exc import ProgrammingError

from app.services import kb_admin
from tests.api.identity_support import needs_services, sql
from tests.api.test_voice_api import voice_app
from tests.security.test_authz_matrix import staff_browser

pytestmark = [pytest.mark.integration, needs_services]
KB = "/api/v1/admin/kb"
SRC = "zz_admin_test"


@pytest.fixture(autouse=True)
def document() -> Any:
    def wipe() -> None:
        sql("DELETE FROM kb_documents WHERE source_id = %s", (SRC,))

    wipe()
    sql(
        "INSERT INTO kb_documents (source_id, title, publisher, url, language, licence_note) "
        "VALUES (%s, 't', 'p', 'https://example.org/x.pdf', 'bn', 'l')",
        (SRC,),
    )
    sql(
        "INSERT INTO kb_chunks (id, source_id, page, disease, topic, text, tokens, method, "
        "content_sha256) VALUES ('zz-admin-1', %s, 1, 'tungro', 'symptom', 'x', 1, "
        "'manual_transcription', %s)",
        (SRC, "0" * 64),
    )
    yield
    wipe()


def count(action: str) -> int:
    rows = sql("SELECT id FROM audit_log WHERE action = %s AND object_id = %s", (action, SRC))
    return len(rows)


def test_admin_lists_retires_and_reactivates_with_one_audit_row_each():
    with voice_app() as (api, _app):
        admin = staff_browser(api.spawn(), "ADMIN", step_up=True)
        listed = admin.get(f"{KB}/documents").json()
        row = next(d for d in listed["documents"] if d["source_id"] == SRC)
        assert (row["status"], row["chunks"], row["embedded"]) == ("active", 1, 0)
        assert listed["used_for_advice"] is False  # RETRIEVER=legacy: retiring has no effect yet

        first = admin.post(f"{KB}/reindex").json()["kb_version"]
        before = count("kb.retire")
        gone = admin.post(f"{KB}/documents/{SRC}/retire")
        assert gone.status_code == 200 and gone.json()["changed"] is True
        assert gone.json()["kb_version"] != first  # cached advice keyed on it misses (CC-44)
        again = admin.post(f"{KB}/documents/{SRC}/retire").json()
        assert again["changed"] is False and count("kb.retire") == before + 1
        back = admin.post(f"{KB}/documents/{SRC}/activate").json()
        assert back["kb_version"] == first


def test_changes_need_a_step_up_and_change_nothing_without_it():
    with voice_app() as (api, _app):
        admin = staff_browser(api.spawn(), "ADMIN", step_up=False)
        assert admin.get(f"{KB}/documents").status_code == 200
        for path in (f"documents/{SRC}/retire", f"documents/{SRC}/activate", "reindex"):
            r = admin.post(f"{KB}/{path}")
            assert (r.status_code, r.json()["code"]) == (403, "step_up_required")
    assert sql("SELECT status FROM kb_documents WHERE source_id = %s", (SRC,))[0][0] == "active"


def test_bad_ids_and_gap_counts():
    sql(
        "INSERT INTO audit_log (action, actor_role, tenant_id, object_type, object_id) "
        "VALUES ('kb.gap', 'system', 'real', 'disease', 'zz_gap_test')"
    )
    sql(
        "INSERT INTO audit_log (action, actor_role, tenant_id, object_type, object_id, after) "
        "VALUES ('advice.rejected', 'system', 'real', 'disease', 'tungro', "
        """'{"rules": ["V5_banned", "V1_shape"]}')"""
    )
    with voice_app() as (api, _app):
        admin = staff_browser(api.spawn(), "ADMIN", step_up=True)
        for bad in ("UPPER", "a", "x;DROP", "zz_missing"):
            assert admin.post(f"{KB}/documents/{bad}/retire").status_code == 404
        body = admin.get(f"{KB}/gaps").json()
    gaps, rules = body["gaps"], {r["rule"]: r for r in body["rejected_advice"]}
    assert set(body["advice_cache_today"]) == {"hits", "misses", "hit_ratio"}
    assert rules["V5_banned"]["blocking"] is True and rules["V1_shape"]["blocking"] is False
    assert any(g["disease"] == "zz_gap_test" and g["times"] >= 1 for g in gaps)


def test_missing_tables_answer_503_not_500(monkeypatch):
    """The live database has no kb tables until migration 0007 is applied there."""

    async def missing(*_a: Any) -> Any:
        raise ProgrammingError("SELECT", {}, SimpleNamespace(sqlstate="42P01"))

    monkeypatch.setattr(kb_admin.kb_store, "record_version", missing)
    with voice_app() as (api, _app):
        admin = staff_browser(api.spawn(), "ADMIN", step_up=True)
        assert admin.post(f"{KB}/reindex").status_code == 503
