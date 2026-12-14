"""Pure helpers of the KB loader (spec 10.2 step 6, 10.9; CC-44). DB behaviour: integration."""

from __future__ import annotations

import pytest

from app.rag import kb_store

CHUNK = {"text": "ধান", "context": "ভূমিকা", "disease": "tungro", "topic": "symptom"}


def test_content_hash_changes_with_text_context_and_tags():
    base = kb_store.content_sha256(CHUNK)
    assert base == kb_store.content_sha256(dict(CHUNK))
    for key, value in [("text", "ধান২"), ("context", ""), ("disease", "ufra"), ("topic", "cause"),
                       ("stage", "tillering")]:  # fmt: skip
        assert kb_store.content_sha256({**CHUNK, key: value}) != base, key


def test_content_hash_has_no_field_boundary_collisions():
    a = kb_store.content_sha256({**CHUNK, "text": "ab", "context": "c"})
    b = kb_store.content_sha256({**CHUNK, "text": "a", "context": "bc"})
    assert a != b


def test_kb_version_is_order_independent_and_tracks_embedder():
    rows = [("a", "1" * 64, None), ("b", "2" * 64, "f" * 64)]
    assert kb_store.kb_version(rows) == kb_store.kb_version(list(reversed(rows)))
    assert kb_store.kb_version(rows) != kb_store.kb_version([rows[0], ("b", "2" * 64, None)])
    assert kb_store.kb_version(rows) != kb_store.kb_version(rows[:1])
    assert len(kb_store.kb_version([])) == 64


def test_passage_text_puts_context_first():
    assert kb_store.passage_text(CHUNK) == "ভূমিকা ধান"
    assert kb_store.passage_text({"text": "ধান"}) == "ধান"


def test_vector_literal_format():
    assert kb_store.vector_literal([0.5, -0.25]) == "[0.5000000,-0.2500000]"


def test_document_row_trims_and_maps():
    doc = {"id": "brri_x", "title": "t" * 500, "publisher": "p", "url": "https://x.org",
           "licence_note": "l", "sha256": ""}  # fmt: skip
    row = kb_store.document_row(doc, "bn")
    assert row["source_id"] == "brri_x" and len(row["title"]) == 400 and row["sha256"] is None
    assert set(row) == set(kb_store.DOC_FIELDS)


@pytest.mark.parametrize("missing", ["id", "title", "url"])
def test_document_row_requires_fields(missing):
    doc = {"id": "x", "title": "t", "publisher": "p", "url": "u", "licence_note": "l"}
    del doc[missing]
    with pytest.raises(KeyError):
        kb_store.document_row(doc, "bn")
