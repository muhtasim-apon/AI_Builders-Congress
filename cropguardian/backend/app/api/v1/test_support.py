"""Test-only helpers. Mounted ONLY when CG_ENV=test (see `app.main`); it reads captured SMS
codes and email links that production never exposes, and can reset rate-limit counters
between tests. A startup assertion and a boot test prove it is absent everywhere else."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request, Response

from app.api import deps
from app.api.v1.auth import _session_reply
from app.core.errors import AppError
from app.services import demo as demo_service

router = APIRouter(prefix="/api/v1/__test__", tags=["test-only"], include_in_schema=False)


def _mailbox(container: deps.Container):  # type: ignore[no-untyped-def]
    if container.settings.cg_env != "test" or container.notifier.mailbox is None:
        raise AppError(404, "not_found")
    return container.notifier.mailbox


@router.get("/sms/{phone}")
async def last_sms_code(phone: str, container: deps.Ctn) -> dict[str, str]:
    box = _mailbox(container)
    if phone not in box.sms:
        raise AppError(404, "not_found")
    return {"code": box.last_code(phone)}


@router.get("/email-link")
async def last_email_link(email: str, container: deps.Ctn) -> dict[str, str]:
    box = _mailbox(container)
    if email.lower() not in box.links:
        raise AppError(404, "not_found")
    return {"link": box.last_link(email)}


@router.post("/demo-admin-session", status_code=201)
async def demo_admin_session(
    container: deps.Ctn, ctx: deps.Ctx, response: Response
) -> dict[str, Any]:
    """The demo admin is hidden from the public demo (services/demo.py); tests open it here."""
    _mailbox(container)
    token, data = await demo_service.start_demo_session(
        container.engine, container.sessions, ctx, "DEMO_ADMIN", allow_hidden=True
    )
    return await _session_reply(container, response, token, data, "home")


@router.post("/reset-limits", status_code=204)
async def reset_limits(request: Request, container: deps.Ctn, failures: bool = False) -> None:
    _mailbox(container)
    if container.redis is not None:
        async for key in container.redis.scan_iter("cg:rl:*"):
            await container.redis.delete(key)
        if failures:  # also forget login-failure counters / locks
            async for key in container.redis.scan_iter("cg:lf:*"):
                await container.redis.delete(key)
