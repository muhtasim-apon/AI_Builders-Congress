"""Demo simulation console API (Gantt P8; DECISIONS D-055). Demo admin only; real admins get 404.

GET    /api/v1/admin/simulations                  the scenarios S1-S4
POST   /api/v1/admin/simulations/{scenario}       run one (optional seed) -> run id + drafts
GET    /api/v1/admin/simulations/{run_id}         progress: reports, alerts and their status
GET    /api/v1/admin/simulations/{run_id}/events  the same as Server-Sent Events until decided
DELETE /api/v1/admin/simulations                  remove all simulated demo data
"""

from __future__ import annotations

import secrets
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from app.api import deps
from app.api.v1.account import AdminP
from app.core import sse
from app.core.errors import AppError
from app.services.simulation import SimulationService

router = APIRouter(prefix="/api/v1/admin", dependencies=deps.COMMON_DEPS, tags=["simulation"])


def sim_of(container: deps.Ctn) -> SimulationService:
    if container.simulation is None:
        raise AppError(503, "service_unavailable")
    return container.simulation


class RunIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    seed: int | None = Field(default=None, ge=0, lt=2**32)


@router.get("/simulations")
async def list_scenarios(p: AdminP, container: deps.Ctn) -> dict[str, Any]:
    return {"scenarios": sim_of(container).scenarios(p), "synthetic": True}


@router.post("/simulations/{scenario}", status_code=201)
async def run_scenario(
    scenario: str, body: RunIn, p: AdminP, container: deps.Ctn, ctx: deps.Ctx
) -> dict[str, Any]:
    sim = sim_of(container)
    sim.scenarios(p)  # 401/404 before spending the rate budget
    await container.limiter.enforce("simulation", p.user_id)
    seed = body.seed if body.seed is not None else secrets.randbelow(2**32)
    return await sim.run(p, scenario, seed, request_id=ctx.request_id, ip_hash=ctx.ip_hash)


@router.get("/simulations/{run_id}")
async def run_status(run_id: str, p: AdminP, container: deps.Ctn) -> dict[str, Any]:
    return await sim_of(container).status(p, run_id)


def _settled(view: dict[str, Any]) -> bool:
    alerts = view.get("alerts") or []
    return bool(alerts) and all(a["status"] != "draft" for a in alerts)


@router.get(
    "/simulations/{run_id}/events",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def run_events(
    run_id: str, request: Request, p: AdminP, container: deps.Ctn
) -> StreamingResponse:
    """Watch a run: an event whenever a draft appears or is decided; ends when every draft is
    decided or after 5 minutes."""
    if not sse.origin_ok(request.headers.get("origin"), deps.allowed_origins(container.settings)):
        raise AppError(403, "origin_not_allowed")
    sim = sim_of(container)
    await sim.status(p, run_id)  # 404 before any stream or slot
    key = await sse.acquire_slot(container.redis, p.user_id)
    redis = container.redis

    async def fetch() -> dict[str, Any]:
        return await sim.status(p, run_id)

    async def body() -> Any:
        try:
            async for frame in sse.poll_stream(
                fetch, _settled, event="progress", max_seconds=300, interval=2.0
            ):
                if await request.is_disconnected():
                    return
                yield frame
        finally:
            if redis is not None:
                await sse.release_slot(redis, key)

    return StreamingResponse(body(), media_type="text/event-stream", headers=sse.HEADERS)


@router.delete("/simulations")
async def clear_simulations(p: AdminP, container: deps.Ctn, ctx: deps.Ctx) -> dict[str, int]:
    return await sim_of(container).clear(p, request_id=ctx.request_id, ip_hash=ctx.ip_hash)
