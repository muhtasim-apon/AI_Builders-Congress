"""Knowledge-base administration (spec 10.2, 16.21 row 5; DECISIONS D-061). Real admins only.

List documents, retire or re-activate one, re-record the KB version, and see which diseases had no
usable passage. There is no web upload: ingestion stays an operator command (pinned SHA-256,
isolated parser), so the API never parses a file or fetches a URL.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.authz import Principal, authorize
from app.core.errors import AppError
from app.core.tenancy import db_context_for
from app.db.session import session_scope
from app.domain import validator_rules
from app.rag import kb_store
from app.services import events
from app.services.advice_cache import AdviceCache

_SOURCE_ID = re.compile(r"^[a-z0-9_]{3,64}$")
UNDEFINED_TABLE = "42P01"
GAP_DAYS = 30


def tables_missing(exc: BaseException) -> bool:
    """True when migration 0007 has not been applied to this database."""
    orig = getattr(exc, "orig", None)
    state = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    return isinstance(exc, ProgrammingError) and state == UNDEFINED_TABLE


class KbAdminService:
    def __init__(
        self, engine: AsyncEngine, retriever_mode: str, cache: AdviceCache | None = None
    ) -> None:
        self.engine = engine
        self.cache = cache
        # Retiring only changes advice when the app reads the database; say so in every answer.
        self.live = retriever_mode == "hybrid"

    @asynccontextmanager
    async def _session(self, p: Principal) -> AsyncIterator[AsyncSession]:
        """The admin's own database context; 503 while the kb tables do not exist."""
        try:
            async with session_scope(self.engine, db_context_for(p.user_id, p.role)) as db:
                yield db
        except ProgrammingError as exc:
            if tables_missing(exc):
                raise AppError(503, "service_unavailable") from exc
            raise

    async def documents(self, p: Principal) -> dict[str, Any]:
        authorize(p, "kb:read")
        async with self._session(p) as db:
            rows = await db.execute(
                text(
                    "SELECT d.source_id, d.title, d.publisher, d.url, d.language, d.licence_note, "
                    "d.status, d.retired_at, count(c.id) AS chunks, "
                    "count(c.embedding) AS embedded "
                    "FROM kb_documents d LEFT JOIN kb_chunks c ON c.source_id = d.source_id "
                    "GROUP BY d.source_id ORDER BY d.source_id LIMIT 500"
                )
            )
            docs = [
                {**r, "retired_at": r["retired_at"].isoformat() if r["retired_at"] else None}
                for r in rows.mappings().all()
            ]
        return {"documents": docs, "used_for_advice": self.live}

    async def set_status(
        self, p: Principal, source_id: str, status: str, *, request_id: str, ip_hash: str
    ) -> dict[str, Any]:
        """Retire or activate. Repeating a call changes nothing and writes no second event."""
        authorize(p, "kb:write")
        if status not in ("active", "retired"):
            raise ValueError("bad status")
        if not _SOURCE_ID.match(source_id):
            raise AppError(404, "not_found")
        async with self._session(p) as db:
            old = (
                await db.execute(
                    text("SELECT status FROM kb_documents WHERE source_id = :s FOR UPDATE"),
                    {"s": source_id},
                )
            ).scalar()
            if old is None:
                raise AppError(404, "not_found")
            if old != status:
                await db.execute(
                    text(
                        "UPDATE kb_documents SET status = CAST(:st AS text), retired_at = "
                        "CASE WHEN CAST(:st AS text) = 'retired' THEN now() END "
                        "WHERE source_id = :s"
                    ),
                    {"st": status, "s": source_id},
                )
            version = (await kb_store.record_version(db))["kb_version"]
            if old != status:
                await events.record(
                    db,
                    action="kb.retire" if status == "retired" else "kb.activate",
                    actor_id=p.user_id,
                    actor_role=p.role,
                    tenant_id=p.tenant_id,
                    object_type="kb_document",
                    object_id=source_id,
                    request_id=request_id,
                    ip_hash=ip_hash,
                    before={"status": old},
                    after={"status": status, "kb_version": version},
                )
        return {
            "source_id": source_id,
            "status": status,
            "changed": old != status,
            "kb_version": version,
            "used_for_advice": self.live,
        }

    async def reindex(self, p: Principal, *, request_id: str, ip_hash: str) -> dict[str, Any]:
        """Recompute and record the KB version. Embeddings are made by `ingest load`, not here."""
        authorize(p, "kb:write")
        async with self._session(p) as db:
            result = await kb_store.record_version(db)
            await events.record(
                db,
                action="kb.reindex",
                actor_id=p.user_id,
                actor_role=p.role,
                tenant_id=p.tenant_id,
                object_type="kb",
                request_id=request_id,
                ip_hash=ip_hash,
                after=result,
            )
        return {**result, "used_for_advice": self.live}

    async def gaps(self, p: Principal) -> dict[str, Any]:
        """Failed retrieval gates per disease and refused model answers per rule: counts only."""
        authorize(p, "kb:read")
        async with self._session(p) as db:
            rows = await db.execute(
                text(
                    "SELECT object_id AS disease, count(*) AS times, max(at) AS last_at "
                    "FROM audit_log WHERE action = 'kb.gap' "
                    "AND at > now() - make_interval(days => :d) "
                    "GROUP BY object_id ORDER BY times DESC, disease LIMIT 100"
                ),
                {"d": GAP_DAYS},
            )
            found = [{**r, "last_at": r["last_at"].isoformat()} for r in rows.mappings().all()]
            rejected = await db.execute(
                text(
                    "SELECT rule, count(*) AS times FROM audit_log, "
                    "jsonb_array_elements_text(after->'rules') AS rule "
                    "WHERE action = 'advice.rejected' "
                    "AND at > now() - make_interval(days => :d) "
                    "GROUP BY rule ORDER BY times DESC, rule LIMIT 50"
                ),
                {"d": GAP_DAYS},
            )
            rules = [
                {**r, "blocking": r["rule"] in validator_rules.BLOCKING}
                for r in rejected.mappings().all()
            ]
        return {
            "days": GAP_DAYS,
            "gaps": found,
            "rejected_advice": rules,
            "advice_cache_today": await self.cache.stats() if self.cache is not None else None,
        }
