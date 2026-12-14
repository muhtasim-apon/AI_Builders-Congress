"""Load processed chunks into Postgres (spec 10.2 steps 6-7; DECISIONS D-059).

Idempotent: documents and chunks are upserted; a chunk is re-embedded only when its content
(text, context, tags) or the embedder changed; chunks of a loaded source that are no longer
produced are deleted. Afterwards `kb_version` = sha256 over the active chunks' ids, content
hashes and embedder is recorded in `kb_versions` (cache keys use it, spec 10.9 / CC-44).

Runs in the SYSTEM database context (operator CLI / seed), never from a request.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.rag.embedder import MODEL_SHA256, Embedder

DOC_FIELDS = ("source_id", "title", "publisher", "url", "language", "licence_note", "sha256")


def content_sha256(chunk: Mapping[str, Any]) -> str:
    """Hash of everything retrieval depends on: text, context and tags."""
    parts = [
        chunk["text"],
        chunk.get("context", ""),
        chunk["disease"],
        chunk["topic"],
        str(chunk.get("stage") or ""),
    ]
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def passage_text(chunk: Mapping[str, Any]) -> str:
    """What gets embedded: the situating context, then the verbatim passage (D-037)."""
    return f"{chunk.get('context', '')} {chunk['text']}".strip()


def kb_version(rows: Iterable[tuple[str, str, str | None]]) -> str:
    """sha256 over sorted (chunk id, content hash, embedder) of the active chunks: a new text, tag
    or embedding model changes retrieval, so it must change the version (cache keys, CC-44)."""
    body = "\n".join(f"{cid}\t{sha}\t{emb or '-'}" for cid, sha, emb in sorted(rows, key=str))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def vector_literal(values: Sequence[float]) -> str:
    return "[" + ",".join(f"{v:.7f}" for v in values) + "]"


def document_row(doc: Mapping[str, Any], language: str) -> dict[str, Any]:
    return {
        "source_id": str(doc["id"]),
        "title": str(doc["title"])[:400],
        "publisher": str(doc["publisher"])[:300],
        "url": str(doc["url"]),
        "language": language,
        "licence_note": str(doc["licence_note"])[:1000],
        "sha256": doc.get("sha256") or None,
    }


async def load(
    session: AsyncSession,
    documents: Sequence[Mapping[str, Any]],
    chunks: Sequence[Mapping[str, Any]],
    embedder: Embedder | None,
) -> dict[str, Any]:
    """Upsert `documents` (rows from `document_row`) and their `chunks`; returns a summary."""
    loaded_sources = {d["source_id"] for d in documents}
    unknown = {c["source_id"] for c in chunks} - loaded_sources
    if unknown:
        raise ValueError(f"chunks reference unregistered sources: {sorted(unknown)}")
    for doc in documents:
        await session.execute(
            text(
                "INSERT INTO kb_documents (source_id, title, publisher, url, language, "
                "licence_note, sha256) VALUES (:source_id, :title, :publisher, :url, :language, "
                ":licence_note, :sha256) ON CONFLICT (source_id) DO UPDATE SET "
                "title = EXCLUDED.title, publisher = EXCLUDED.publisher, url = EXCLUDED.url, "
                "language = EXCLUDED.language, licence_note = EXCLUDED.licence_note, "
                "sha256 = EXCLUDED.sha256"
            ),
            {k: doc[k] for k in DOC_FIELDS},
        )
    existing = {
        row.id: (row.content_sha256, row.embedder)
        for row in (
            await session.execute(
                text(
                    "SELECT id, content_sha256, embedder FROM kb_chunks "
                    "WHERE source_id = ANY(:sources)"
                ),
                {"sources": sorted(loaded_sources)},
            )
        ).all()
    }
    embedder_id = MODEL_SHA256 if embedder is not None else None
    to_embed = []
    written = skipped = 0
    for chunk in chunks:
        digest = content_sha256(chunk)
        old = existing.get(chunk["id"])
        if old is not None and old[0] == digest and (embedder_id is None or old[1] == embedder_id):
            skipped += 1
            continue
        to_embed.append((chunk, digest))
    vectors = (
        embedder.embed_passages([passage_text(c) for c, _ in to_embed])
        if embedder is not None and to_embed
        else None
    )
    for i, (chunk, digest) in enumerate(to_embed):
        params = {
            "id": chunk["id"],
            "source_id": chunk["source_id"],
            "page": int(chunk["page"]),
            "heading_path": list(chunk.get("heading_path") or []),
            "disease": chunk["disease"],
            "topic": chunk["topic"],
            "stage": chunk.get("stage"),
            "text": chunk["text"],
            "context": chunk.get("context", ""),
            "tokens": int(chunk["tokens"]),
            "method": chunk["method"],
            "content_sha256": digest,
            "embedding": vector_literal(vectors[i]) if vectors is not None else None,
            "embedder": embedder_id,
        }
        await session.execute(
            text(
                "INSERT INTO kb_chunks (id, source_id, page, heading_path, disease, topic, stage, "
                "text, context, tokens, method, content_sha256, embedding, embedder) VALUES "
                "(:id, :source_id, :page, :heading_path, :disease, :topic, :stage, :text, "
                ":context, :tokens, :method, :content_sha256, CAST(:embedding AS vector), "
                ":embedder) ON CONFLICT (id) DO UPDATE SET source_id = EXCLUDED.source_id, "
                "page = EXCLUDED.page, heading_path = EXCLUDED.heading_path, "
                "disease = EXCLUDED.disease, topic = EXCLUDED.topic, stage = EXCLUDED.stage, "
                "text = EXCLUDED.text, context = EXCLUDED.context, tokens = EXCLUDED.tokens, "
                "method = EXCLUDED.method, content_sha256 = EXCLUDED.content_sha256, "
                "embedding = COALESCE(EXCLUDED.embedding, kb_chunks.embedding), "
                "embedder = COALESCE(EXCLUDED.embedder, kb_chunks.embedder)"
            ),
            params,
        )
        written += 1
    keep = [c["id"] for c in chunks]
    removed = (
        await session.execute(
            text("DELETE FROM kb_chunks WHERE source_id = ANY(:sources) AND NOT (id = ANY(:keep))"),
            {"sources": sorted(loaded_sources), "keep": keep},
        )
    ).rowcount
    return await record_version(session) | {
        "written": written,
        "unchanged": skipped,
        "removed": removed,
        "embedded_now": 0 if vectors is None else len(vectors),
    }


async def record_version(session: AsyncSession) -> dict[str, Any]:
    """Compute kb_version over active chunks and store it (no-op if unchanged)."""
    # One writer at a time: two admins retiring different documents must not both record a version
    # computed without the other's change. Released when the transaction ends.
    await session.execute(text("SELECT pg_advisory_xact_lock(hashtext('kb_version'))"))
    rows = (
        await session.execute(
            text(
                "SELECT c.id, c.content_sha256, c.embedder FROM kb_chunks c "
                "JOIN kb_documents d ON d.source_id = c.source_id WHERE d.status = 'active'"
            )
        )
    ).all()
    version = kb_version((r.id, r.content_sha256, r.embedder) for r in rows)
    embedded = sum(1 for r in rows if r.embedder)
    embedders = {r.embedder for r in rows if r.embedder}
    await session.execute(
        text(
            "INSERT INTO kb_versions (version, chunk_count, embedded, embedder) "
            "VALUES (:v, :n, :e, :m) ON CONFLICT (version) DO NOTHING"
        ),
        {
            "v": version,
            "n": len(rows),
            "e": embedded,
            "m": next(iter(embedders)) if len(embedders) == 1 else None,
        },  # fmt: skip
    )
    return {"kb_version": version, "chunks": len(rows), "embedded": embedded}
