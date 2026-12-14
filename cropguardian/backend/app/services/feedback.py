"""Farmer feedback on advice (Gantt P6 "feedback endpoint"; DECISIONS D-054).

One yes/no answer (plus an optional fixed reason code) per farmer per scan or per voice turn;
answering again changes it. No free text is accepted, so feedback can never carry personal data
or words into a place staff can read. Staff see only counts.
"""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.authz import Principal, Resource, authorize
from app.core.clock import utcnow
from app.core.errors import AppError
from app.core.tenancy import db_context_for
from app.db.session import session_scope

REASONS = frozenset({"wrong_disease", "unclear", "not_practical", "worked", "other"})
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
Target = Literal["scan", "turn"]
_UPSERT = (
    "INSERT INTO advice_feedback (tenant_id, user_id, {col}, helpful, reason, synthetic) "
    "VALUES (:t, CAST(:u AS uuid), CAST(:i AS uuid), :h, :r, :s) "
    "ON CONFLICT ON CONSTRAINT {uq} DO UPDATE SET helpful = EXCLUDED.helpful, "
    "reason = EXCLUDED.reason, updated_at = now() RETURNING helpful, reason, updated_at"
)
# Complete SQL per target, built once from constants: nothing from the request becomes SQL text.
_TARGETS: dict[str, tuple[str, str]] = {
    "scan": ("SELECT 1 FROM scans WHERE id = CAST(:i AS uuid) AND advice_source <> 'none'",
             _UPSERT.format(col="scan_id", uq="uq_feedback_scan")),
    "turn": ("SELECT 1 FROM voice_turns WHERE id = CAST(:i AS uuid) AND action = 'advise'",
             _UPSERT.format(col="turn_id", uq="uq_feedback_turn")),
}  # fmt: skip


class FeedbackService:
    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    async def give(
        self, p: Principal, target: Target, target_id: str, *, helpful: bool, reason: str | None
    ) -> dict[str, Any]:
        authorize(p, "feedback:give", Resource(owner_id=p.user_id, tenant_id=p.tenant_id))
        if target not in _TARGETS or not _UUID.fullmatch(target_id):
            raise AppError(404, "not_found")
        if reason is not None and reason not in REASONS:
            raise AppError(422, "reason_invalid")
        exists_sql, upsert_sql = _TARGETS[target]
        ctx = db_context_for(p.user_id, p.role, p.region_codes)
        async with session_scope(self.engine, ctx) as db:
            # RLS: only the farmer's own scan/turn is visible; a foreign id looks missing (404).
            # Feedback only makes sense on an answer that carried advice.
            if (await db.execute(text(exists_sql), {"i": target_id})).first() is None:
                raise AppError(404, "not_found")
            row = (
                (
                    await db.execute(
                        text(upsert_sql),
                        {
                            "t": p.tenant_id,
                            "u": p.user_id,
                            "i": target_id,
                            "h": helpful,
                            "r": reason,
                            "s": p.tenant_id == "demo",
                        },
                    )
                )
                .mappings()
                .one()
            )
        return {
            "target": target,
            "id": target_id,
            "helpful": row["helpful"],
            "reason": row["reason"],
            "updated_at": row["updated_at"].isoformat(),
        }

    async def counts(self, p: Principal, days: int = 30) -> dict[str, Any]:
        """Staff-only totals for the reviewer page: helpful / not helpful per target kind."""
        authorize(p, "scans:stats")
        days = max(1, min(days, 90))
        ctx = db_context_for(p.user_id, p.role, p.region_codes)
        async with session_scope(self.engine, ctx) as db:
            rows = (
                await db.execute(
                    text(
                        "SELECT (scan_id IS NOT NULL) AS on_scan, helpful, count(*) "
                        "FROM advice_feedback WHERE created_at >= :since GROUP BY 1, 2"
                    ),
                    {"since": utcnow() - timedelta(days=days)},
                )
            ).all()
        out = {k: {"helpful": 0, "not_helpful": 0} for k in ("scan", "voice")}
        for on_scan, helpful, count in rows:
            out["scan" if on_scan else "voice"]["helpful" if helpful else "not_helpful"] = int(
                count
            )
        return {"days": days, **out}
