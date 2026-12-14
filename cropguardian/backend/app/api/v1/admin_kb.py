"""Knowledge-base administration API (Gantt 22 Oct; spec 10.2; DECISIONS D-061). Real admins only;
everyone else, the demo admin included, gets 404. Writes need a fresh step-up.

GET  /api/v1/admin/kb/documents                        documents, status and chunk counts
POST /api/v1/admin/kb/documents/{source_id}/retire     stop citing a document
POST /api/v1/admin/kb/documents/{source_id}/activate   cite it again
POST /api/v1/admin/kb/reindex                          recompute and record the KB version
GET  /api/v1/admin/kb/gaps                             diseases with no usable passage (counts)
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.api import deps
from app.api.v1.account import AdminP
from app.core.authz import authorize
from app.core.errors import AppError
from app.services.kb_admin import KbAdminService

router = APIRouter(prefix="/api/v1/admin/kb", dependencies=deps.COMMON_DEPS, tags=["admin-kb"])


def service(container: deps.Ctn) -> KbAdminService:
    if container.kb_admin is None:
        raise AppError(503, "service_unavailable")
    return container.kb_admin


@router.get("/documents")
async def list_documents(p: AdminP, container: deps.Ctn) -> dict[str, Any]:
    return await service(container).documents(p)


@router.post("/documents/{source_id}/retire")
async def retire_document(
    source_id: str, p: AdminP, container: deps.Ctn, ctx: deps.Ctx
) -> dict[str, Any]:
    authorize(p, "kb:write")  # before spending the rate budget
    await container.limiter.enforce("admin", p.user_id)
    return await service(container).set_status(
        p, source_id, "retired", request_id=ctx.request_id, ip_hash=ctx.ip_hash
    )


@router.post("/documents/{source_id}/activate")
async def activate_document(
    source_id: str, p: AdminP, container: deps.Ctn, ctx: deps.Ctx
) -> dict[str, Any]:
    authorize(p, "kb:write")
    await container.limiter.enforce("admin", p.user_id)
    return await service(container).set_status(
        p, source_id, "active", request_id=ctx.request_id, ip_hash=ctx.ip_hash
    )


@router.post("/reindex")
async def reindex(p: AdminP, container: deps.Ctn, ctx: deps.Ctx) -> dict[str, Any]:
    authorize(p, "kb:write")
    await container.limiter.enforce("admin", p.user_id)
    return await service(container).reindex(p, request_id=ctx.request_id, ip_hash=ctx.ip_hash)


@router.get("/gaps")
async def list_gaps(p: AdminP, container: deps.Ctn) -> dict[str, Any]:
    return await service(container).gaps(p)
