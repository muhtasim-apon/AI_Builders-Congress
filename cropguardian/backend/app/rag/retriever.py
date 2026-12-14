"""Hybrid retriever over Postgres (spec 10.4; DECISIONS D-060).

vector top-20 (HNSW cosine, ef_search 64) + keyword top-20 (`simple` tsvector) -> RRF k=60 ->
top-8 with a per-page cap -> retrieval gate. In `keyword_only` mode (no model, or the
model failed to load) only the keyword ranker runs and the gate relies on disease support.

Reads run in an EMPTY database context (no user, no role): RLS then shows only chunks of active
documents, and the SQL also joins `status = 'active'` so a retired document is never cited even
from a privileged context (CC-44). The metadata filter `crop='rice' AND disease IN (dx,'general')`
is applied inside each ranker: with a few dozen chunks a post-filter could leave the diagnosed
disease outside both top-20 lists, and filtering first gives the same final order otherwise.
At most 3 statements per retrieval (SET ef_search, vector, keyword).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.session import DbContext, session_scope
from app.domain import rag_fusion
from app.rag import embedder as rag_embedder
from app.rag.kb_store import vector_literal

log = structlog.get_logger(__name__)
EF_SEARCH = 64
_FILTER = (
    "FROM kb_chunks c JOIN kb_documents d ON d.source_id = c.source_id AND d.status = 'active' "
    "WHERE c.crop = 'rice' AND (CAST(:any_disease AS boolean) OR c.disease = ANY(:diseases)) "
)
_VECTOR_SQL = text(
    "SELECT c.id, c.source_id, c.page, c.disease, "
    "1 - (c.embedding <=> CAST(:q AS vector)) AS cosine "
    + _FILTER
    + "AND c.embedding IS NOT NULL ORDER BY c.embedding <=> CAST(:q AS vector), c.id LIMIT :n"
)
_KEYWORD_SQL = text(
    "SELECT c.id, c.source_id, c.page, c.disease "
    + _FILTER
    + "AND c.content_tsv @@ websearch_to_tsquery('simple', :w) "
    "ORDER BY ts_rank_cd(c.content_tsv, websearch_to_tsquery('simple', :w)) DESC, c.id LIMIT :n"
)


@dataclass(frozen=True)
class Retrieval:
    ids: list[str]
    mode: str  # hybrid | keyword_only
    gate: rag_fusion.Gate
    cosines: dict[str, float] = field(default_factory=dict)
    vector_ids: list[str] = field(default_factory=list)
    keyword_ids: list[str] = field(default_factory=list)


class Retriever:
    def __init__(
        self,
        engine: AsyncEngine,
        settings: Any,
        *,
        min_cosine: float,
        embedder_getter: Callable[[Any], rag_embedder.Embedder | None] = rag_embedder.get_embedder,
    ) -> None:
        self.engine = engine
        self.settings = settings
        self.min_cosine = min_cosine
        self._get_embedder = embedder_getter

    async def retrieve(  # noqa: PLR0913 - keyword-only, mirrors the structured query
        self,
        *,
        disease: str | None,
        disease_bn: str = "",
        disease_en: str = "",
        question: str = "",
        stage_bn: str = "",
        k: int = rag_fusion.TOP_K,
        max_per_page: int = rag_fusion.MAX_PER_PAGE,
    ) -> Retrieval:
        """`disease=None` searches every chunk (evaluation only; the app always has a disease)."""
        query = rag_fusion.build_query(disease_bn, disease_en, stage_bn=stage_bn, question=question)
        model = self._get_embedder(self.settings)
        vector_q = None
        if model is not None:
            try:  # CPU-bound (~tens of ms): keep the event loop free
                vector_q = (await asyncio.to_thread(model.embed_queries, [query]))[0]
            except Exception as exc:  # out of memory, runtime error: keywords still work
                log.warning("query_embedding_failed", error=type(exc).__name__)
        params = {
            "any_disease": disease is None,
            "diseases": [disease, "general"] if disease else ["general"],
            "n": rag_fusion.CANDIDATES,
        }
        words = rag_fusion.keyword_query(query)
        async with session_scope(self.engine, DbContext()) as db:
            vector_rows: list[Any] = []
            if vector_q is not None:
                await db.execute(text(f"SET LOCAL hnsw.ef_search = {EF_SEARCH}"))
                vector_rows = list(
                    (await db.execute(_VECTOR_SQL, {**params, "q": vector_literal(vector_q)}))
                    .mappings()
                    .all()
                )
            keyword_rows: list[Any] = []
            if words:
                keyword_rows = list(
                    (await db.execute(_KEYWORD_SQL, {**params, "w": words})).mappings().all()
                )
        cands: dict[str, rag_fusion.Candidate] = {}
        for r in [*vector_rows, *keyword_rows]:
            prev = cands.get(r["id"])
            cosine = float(r["cosine"]) if "cosine" in r else None
            if prev is None or (prev.cosine is None and cosine is not None):
                cands[r["id"]] = rag_fusion.Candidate(
                    r["id"], r["source_id"], int(r["page"]), r["disease"], cosine
                )
        vector_ids = [r["id"] for r in vector_rows]
        keyword_ids = [r["id"] for r in keyword_rows]
        fused = [cid for cid, _ in rag_fusion.rrf([vector_ids, keyword_ids])]
        top = rag_fusion.diversify(fused, cands, limit=k, max_per_page=max_per_page)
        verdict = rag_fusion.gate([cands[i] for i in top], disease, self.min_cosine)
        return Retrieval(
            ids=top,
            mode="hybrid" if vector_q is not None else "keyword_only",
            gate=verdict,
            cosines={i: c.cosine for i, c in cands.items() if c.cosine is not None},
            vector_ids=vector_ids,
            keyword_ids=keyword_ids,
        )
