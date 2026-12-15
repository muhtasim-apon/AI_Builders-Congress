"""Alert delivery, notifications, push and the outbreak map (Gantt P8; DECISIONS D-055).

GET  /api/v1/me/notifications            the signed-in user's in-app notifications (newest first)
POST /api/v1/me/notifications/{id}/read  mark one as read (404 for anyone else's)
GET  /api/v1/push/vapid-key              whether Web Push is on, and the public key if it is
POST /api/v1/push/subscribe              farmer: store this browser's push subscription (encrypted)
POST /api/v1/push/unsubscribe            farmer: remove it
GET  /api/v1/map/summary?days=7|30       diagnosed photos per division + disease, k-anonymous
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from app.api import deps
from app.api.v1.scans import Me, scans_of
from app.core.authz import Resource, authorize
from app.core.errors import AppError
from app.services.alert_notify import AlertNotifier

router = APIRouter(prefix="/api/v1", dependencies=deps.COMMON_DEPS, tags=["alerts"])


def notifier_of(container: deps.Ctn) -> AlertNotifier:
    if container.alerts is None:
        raise AppError(503, "service_unavailable")
    return container.alerts


class PushKeys(BaseModel):
    model_config = ConfigDict(extra="forbid")
    p256dh: str = Field(max_length=200)
    auth: str = Field(max_length=200)


class PushSubscription(BaseModel):
    model_config = ConfigDict(extra="forbid")
    endpoint: str = Field(max_length=1000)
    keys: PushKeys


class PushEndpoint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    endpoint: str = Field(max_length=1000)


@router.get("/me/notifications")
async def my_notifications(p: Me, container: deps.Ctn) -> dict[str, Any]:
    return await notifier_of(container).list_mine(p)


@router.post("/me/notifications/{notification_id}/read", status_code=204)
async def read_notification(notification_id: str, p: Me, container: deps.Ctn) -> None:
    await notifier_of(container).mark_read(p, notification_id)


@router.get("/push/vapid-key")
async def vapid_key(p: Me, container: deps.Ctn) -> dict[str, Any]:
    authorize(p, "me:read")
    return notifier_of(container).vapid_key()


@router.post("/push/subscribe", status_code=204)
async def push_subscribe(body: PushSubscription, p: Me, container: deps.Ctn) -> None:
    authorize(p, "push:subscribe", Resource(owner_id=p.user_id, tenant_id=p.tenant_id))
    await container.limiter.enforce("feedback", p.user_id)  # same small per-farmer budget
    await notifier_of(container).subscribe(p, body.endpoint, body.keys.p256dh, body.keys.auth)


@router.post("/push/unsubscribe", status_code=204)
async def push_unsubscribe(body: PushEndpoint, p: Me, container: deps.Ctn) -> None:
    authorize(p, "push:subscribe", Resource(owner_id=p.user_id, tenant_id=p.tenant_id))
    await notifier_of(container).unsubscribe(p, body.endpoint)


@router.get("/map/summary")
async def map_summary(
    p: Me, container: deps.Ctn, days: Annotated[int, Query(ge=7, le=30, description="7 or 30")] = 7
) -> dict[str, Any]:
    return await scans_of(container).map_summary(p, days)
