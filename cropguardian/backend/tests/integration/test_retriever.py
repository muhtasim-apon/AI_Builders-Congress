"""Hybrid retriever on real Postgres (spec 10.4; CC-44; DECISIONS D-060)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import psycopg
import pytest
from sqlalchemy import event

from app.rag import embedder as emb
from app.rag.retriever import Retriever
from app.services.scans import ScanService, load_kb
from tests.integration import test_kb_store as kbt
from tests.integration.test_identity_rls import system

pytestmark = kbt.pytestmark
manual_kb = kbt.manual_kb
needs_model = pytest.mark.skipif(not kbt.HAVE_MODEL, reason="embedding model not exported")


def settings(mode):
    return SimpleNamespace(
        embeddings_mode=mode, embedder_dir=str(kbt.MODEL_DIR), embedder_threads=1
    )


def run(mode="keyword_only", *, statements=None, **kw):
    async def go():
        engine = kbt._engine()
        if statements is not None:
            event.listen(
                engine.sync_engine, "before_cursor_execute",
                lambda _c, _cur, sql, *_a: statements.append(sql),
            )  # fmt: skip
        try:
            return await Retriever(engine, settings(mode), min_cosine=0.45).retrieve(**kw)
        finally:
            await engine.dispose()

    emb.reset_for_tests()
    try:
        return asyncio.run(go())
    finally:
        emb.reset_for_tests()


TUNGRO = {"disease": "tungro", "disease_bn": "টুংরো রোগ", "disease_en": "Tungro"}


def test_keyword_mode_returns_only_the_diagnosed_disease(manual_kb):
    got = run(**TUNGRO)
    assert got.mode == "keyword_only" and got.gate.passed and got.cosines == {}
    by_id = load_kb().by_id()
    assert got.ids and {by_id[i].disease for i in got.ids} == {"tungro"}


@needs_model
def test_hybrid_fuses_both_rankers_within_the_query_budget(manual_kb):
    sql: list[str] = []
    got = run("hybrid", statements=sql, **TUNGRO, question="পাতাফড়িং কীভাবে ছড়ায়?")
    assert got.mode == "hybrid" and got.vector_ids and got.keyword_ids
    assert "fs09-tun-p1-management" in got.ids  # the page cap must not drop the management text
    assert len([s for s in sql if "kb_chunks" in s or "hnsw" in s]) == 3


def test_hostile_or_empty_questions_do_not_break_the_search(manual_kb):
    for q in ("", "😀", "'; DROP TABLE kb_chunks; --", "or and not ()&|!:*", "ধান " * 2000):
        assert run(**TUNGRO, question=q).gate.passed


def test_unknown_disease_fails_the_gate(manual_kb):
    got = run(disease="not_a_disease", disease_bn="x", disease_en="y")
    assert got.ids == [] and not got.gate.passed and got.gate.reason == "kb_gap"


def test_retired_document_gives_no_advice_and_records_the_gap(manual_kb):
    source = load_kb().by_id()["fs09-tun-p1-overview"].source_id

    def set_status(sql):
        with psycopg.connect(kbt.API) as conn, conn.cursor() as cur:
            system(cur)
            cur.execute(f"UPDATE kb_documents SET {sql} WHERE source_id = %s", (source,))  # noqa: S608

    def gaps():
        with psycopg.connect(kbt.OWNER) as conn, conn.cursor() as cur:
            cur.execute("SELECT after FROM audit_log WHERE action = 'kb.gap' "
                        "AND object_id = 'tungro'")  # fmt: skip
            return cur.fetchall()

    async def advise():
        engine = kbt._engine()
        try:
            svc = ScanService(engine, None, 5)  # type: ignore[arg-type]
            svc.retriever = Retriever(engine, settings("keyword_only"), min_cosine=0.45)
            return await svc.make_advice("tungro")
        finally:
            await engine.dispose()

    before = len(gaps())
    set_status("status='retired', retired_at=now()")
    try:
        assert asyncio.run(advise()) == ({}, [], "none")
        after = gaps()
        assert len(after) == before + 1
        assert after[-1][0] == {"mode": "keyword_only", "support": 0}
    finally:
        set_status("status='active', retired_at=NULL")
    assert run(**TUNGRO).gate.passed
