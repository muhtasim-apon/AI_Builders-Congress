"""Real-Postgres tests for migration 0007 + the KB loader (spec 10.2-10.4; 16.21 row 5; CC-44).

19 Oct exit check: chunks searchable (vector and keyword) from a farmer's database context.
Access: everyone reads chunks of ACTIVE documents; retired documents' chunks are invisible except
to admin/system; only admin/system write.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace

import psycopg
import pytest

from app.rag import embedder as emb
from app.rag import ingest, kb_store
from tests.integration.test_identity_rls import ctx, system

OWNER = os.environ.get("TEST_SUPER_DATABASE_URL")
API = os.environ.get("TEST_API_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not (OWNER and API), reason="database URLs not set"),
]
ROOT = Path(__file__).resolve().parents[3]
MODEL_DIR = ROOT / "ml" / "artifacts" / "embedder"
HAVE_MODEL = (MODEL_DIR / emb.MODEL_FILE).is_file()
TEST_SRC = "zz_test_kb_source"


def _engine():
    from app.db.session import make_engine

    return make_engine(SimpleNamespace(database_url=API, db_pool_size=2))


async def _load(documents, chunks, model=None):
    from app.db.session import system_scope

    engine = _engine()
    try:
        async with system_scope(engine) as session:
            return await kb_store.load(session, documents, chunks, model)
    finally:
        await engine.dispose()


def _doc(source_id=TEST_SRC):
    return {"source_id": source_id, "title": "Test doc", "publisher": "Test",
            "url": "https://example.org/x.pdf", "language": "bn", "licence_note": "test",
            "sha256": None}  # fmt: skip


def _chunk(cid, text, disease="tungro", source_id=TEST_SRC):
    return {"id": cid, "source_id": source_id, "page": 1, "heading_path": [], "disease": disease,
            "topic": "symptom", "text": text, "context": "", "tokens": 3,
            "method": "manual_transcription"}  # fmt: skip


@pytest.fixture
def clean():
    yield
    with psycopg.connect(OWNER, autocommit=True) as conn:
        conn.execute("DELETE FROM kb_documents WHERE source_id LIKE 'zz_test_%'")


@pytest.fixture(scope="module")
def manual_kb():
    """The 39-chunk transcription loaded (idempotent) with embeddings when the model exists."""
    kb = json.loads(ingest.MANUAL_FILE.read_text(encoding="utf-8"))
    chunks = ingest.import_manual(kb, ingest.load_index())
    from app.rag import sources as kb_sources

    registry = kb_sources.load_validated(ingest.KB_DIR / "sources.yaml")
    by_id = {d["id"]: d for d in registry["documents"]}
    docs = [kb_store.document_row(by_id[s], "bn") for s in sorted({c["source_id"] for c in chunks})]
    model = (
        emb.Embedder(MODEL_DIR / emb.MODEL_FILE, MODEL_DIR / emb.TOKENIZER_FILE)
        if HAVE_MODEL
        else None
    )
    asyncio.run(_load(docs, chunks, model))
    return SimpleNamespace(kb=kb, model=model)


def test_kb_tables_force_rls_and_have_search_indexes():
    with psycopg.connect(OWNER) as conn, conn.cursor() as cur:
        cur.execute("SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                    "WHERE relname IN ('kb_documents','kb_chunks','kb_versions') ORDER BY 1")  # fmt: skip
        assert all(r[1] and r[2] for r in cur.fetchall())
        cur.execute("SELECT indexdef FROM pg_indexes WHERE tablename = 'kb_chunks'")
        defs = " ".join(r[0] for r in cur.fetchall())
        assert "hnsw (embedding vector_cosine_ops)" in defs and "gin (content_tsv)" in defs


def test_keyword_search_finds_chunks_as_a_farmer(manual_kb):
    with psycopg.connect(API) as conn, conn.cursor() as cur:
        ctx(cur, uid="00000000-0000-0000-0000-000000000001", role="farmer", tenant="real")
        cur.execute(
            "SELECT id, disease FROM kb_chunks WHERE crop = 'rice' AND "
            "content_tsv @@ websearch_to_tsquery('simple', %s) ORDER BY "
            "ts_rank(content_tsv, websearch_to_tsquery('simple', %s)) DESC LIMIT 8",
            ("টুংরো", "টুংরো"),
        )
        rows = cur.fetchall()
    assert rows and {d for _, d in rows} == {"tungro"}


@pytest.mark.skipif(not HAVE_MODEL, reason="run `python -m cg_ml.export.embedder`")
@pytest.mark.parametrize("disease", ["tungro", "rice_blast", "ufra"])
def test_vector_search_finds_the_disease_as_a_farmer(manual_kb, disease):
    query = manual_kb.model.embed_queries([manual_kb.kb["diseases"][disease]["bn"] + " এর লক্ষণ"])[0]
    with psycopg.connect(API) as conn, conn.cursor() as cur:
        ctx(cur, uid="00000000-0000-0000-0000-000000000001", role="farmer", tenant="real")
        cur.execute("SET LOCAL hnsw.ef_search = 64")
        cur.execute(
            "SELECT disease, 1 - (embedding <=> %s::vector) AS cosine FROM kb_chunks "
            "WHERE embedding IS NOT NULL ORDER BY embedding <=> %s::vector LIMIT 3",
            (kb_store.vector_literal(query), kb_store.vector_literal(query)),
        )
        rows = cur.fetchall()
    assert disease in [d for d, _ in rows]
    assert all(0 < c <= 1.0001 for _, c in rows)


def test_farmer_cannot_write_the_kb(manual_kb):
    with psycopg.connect(API) as conn, conn.cursor() as cur:
        ctx(cur, uid="00000000-0000-0000-0000-000000000001", role="farmer", tenant="real")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute("UPDATE kb_documents SET status = 'retired', retired_at = now()")
            if cur.rowcount == 0:  # RLS hides rows from UPDATE: prove writes are refused too
                cur.execute(
                    "INSERT INTO kb_documents (source_id, title, publisher, url, language, "
                    "licence_note) VALUES ('zz_test_evil','t','p','https://x.org','bn','l')"
                )


def test_retired_document_chunks_are_invisible_except_to_admin(clean):
    asyncio.run(_load([_doc()], [_chunk("zz-test-1", "টুংরো রোগের লক্ষণ")]))
    with psycopg.connect(API) as conn, conn.cursor() as cur:
        system(cur)
        cur.execute("UPDATE kb_documents SET status='retired', retired_at=now() WHERE source_id=%s",
                    (TEST_SRC,))  # fmt: skip
        conn.commit()
        ctx(cur, uid="00000000-0000-0000-0000-000000000001", role="farmer", tenant="real")
        cur.execute("SELECT count(*) FROM kb_chunks WHERE source_id = %s", (TEST_SRC,))
        assert cur.fetchone()[0] == 0
        conn.rollback()
        ctx(cur, uid="00000000-0000-0000-0000-000000000002", role="admin", tenant="real")
        cur.execute("SELECT count(*) FROM kb_chunks WHERE source_id = %s", (TEST_SRC,))
        assert cur.fetchone()[0] == 1


def test_loader_is_idempotent_and_versions_follow_content(clean):
    first = asyncio.run(_load([_doc()], [_chunk("zz-test-1", "ক"), _chunk("zz-test-2", "খ")]))
    again = asyncio.run(_load([_doc()], [_chunk("zz-test-1", "ক"), _chunk("zz-test-2", "খ")]))
    assert again["written"] == 0 and again["unchanged"] == 2
    assert again["kb_version"] == first["kb_version"]
    changed = asyncio.run(_load([_doc()], [_chunk("zz-test-1", "ক বদল")]))  # edit + drop one
    assert changed["written"] == 1 and changed["removed"] == 1
    assert changed["kb_version"] != first["kb_version"]  # cached advice keyed on it misses (CC-44)


def test_retiring_changes_the_version(clean):
    loaded = asyncio.run(_load([_doc()], [_chunk("zz-test-1", "ক")]))
    with psycopg.connect(API) as conn, conn.cursor() as cur:
        system(cur)
        cur.execute("UPDATE kb_documents SET status='retired', retired_at=now() WHERE source_id=%s",
                    (TEST_SRC,))  # fmt: skip
        conn.commit()

    async def version_now():
        from app.db.session import system_scope

        engine = _engine()
        try:
            async with system_scope(engine) as session:
                return await kb_store.record_version(session)
        finally:
            await engine.dispose()

    assert asyncio.run(version_now())["kb_version"] != loaded["kb_version"]


def test_chunks_for_unregistered_sources_are_refused(clean):
    with pytest.raises(ValueError, match="unregistered"):
        asyncio.run(_load([_doc()], [_chunk("zz-test-9", "ক", source_id="zz_test_other")]))


def test_database_refuses_bad_chunk_values(clean):
    asyncio.run(_load([_doc()], []))
    bad = [
        ("BAD ID", "tungro", "symptom"),
        ("zz-test-3", "tungro", "pesticide_dose"),  # topic outside the spec list
        ("zz-test-4", "Tungro!", "symptom"),
    ]
    with psycopg.connect(API) as conn, conn.cursor() as cur:
        for cid, disease, topic in bad:
            system(cur)
            with pytest.raises(psycopg.errors.CheckViolation):
                cur.execute(
                    "INSERT INTO kb_chunks (id, source_id, page, disease, topic, text, tokens, "
                    "method, content_sha256) VALUES (%s,%s,1,%s,%s,'x',1,'ocr',%s)",
                    (cid, TEST_SRC, disease, topic, "0" * 64),
                )
            conn.rollback()


def test_demo_admin_cannot_change_the_shared_kb(clean):
    asyncio.run(_load([_doc()], [_chunk("zz-test-1", "টুংরো")]))
    with psycopg.connect(API) as conn, conn.cursor() as cur:
        ctx(cur, uid="00000000-0000-0000-0000-000000000003", role="admin", tenant="demo")
        cur.execute("UPDATE kb_chunks SET text = 'বিষ দিন' WHERE id = 'zz-test-1'")
        assert cur.rowcount == 0  # the row is not even visible for writing
        cur.execute("SELECT count(*) FROM kb_chunks WHERE id = 'zz-test-1'")
        assert cur.fetchone()[0] == 1  # but it can be read like any user
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute("INSERT INTO kb_versions (version, chunk_count, embedded) "
                        "VALUES (%s, 0, 0)", ("a" * 64,))  # fmt: skip
