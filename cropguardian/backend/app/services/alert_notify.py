"""Alert delivery after a reviewer approves (Gantt P8 "fan-out + Web Push + in-app"; D-055).

- `fan_out(alert_id)` runs once per alert (`outbreak_alerts.notified_at` is claimed atomically, so
  a retry or a second approval path never notifies twice). Recipients: farmers of the alert's tenant
  who scanned in that division in the last 30 days AND whose latest `push_alerts` consent is a yes.
  Each gets one in-app `notifications` row (the fixed-template text, a validated in-app link, no
  personal data).
- Web Push: subscriptions are stored with the endpoint and keys ENCRYPTED and the endpoint hashed
  for uniqueness. Sending needs VAPID keys and the `pywebpush` library (spec 3); without either,
  delivery is in-app only and the app says so (`/push/vapid-key` answers `enabled: false`).
- Nothing here is called before a human approved the alert (CLAUDE.md: alerts need approval).
"""

from __future__ import annotations

import asyncio
import importlib
import json
import re
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core import security
from app.core.authz import Principal, authorize
from app.core.clock import utcnow
from app.core.config import Settings
from app.core.errors import AppError
from app.core.logging import get_logger
from app.core.tenancy import db_context_for
from app.db.session import session_scope, system_scope

RECENT = timedelta(days=30)
ALERT_LINK = "/app/alerts"
PUSH_PURPOSE = "push_subscription"
MAX_PUSH_FAILURES = 3
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_B64URL = re.compile(r"^[A-Za-z0-9_-]{16,200}={0,2}$")
# Web Push services browsers use; anything else is refused (SSRF: the endpoint is user-supplied).
PUSH_HOSTS = (
    "fcm.googleapis.com",
    "updates.push.services.mozilla.com",
    ".notify.windows.com",
    ".push.apple.com",
)
log = get_logger("cg.alerts")

_RECIPIENTS_SQL = """
INSERT INTO notifications (tenant_id, user_id, kind, payload, link_path)
SELECT a.tenant_id, u.id, 'outbreak_alert', CAST(:payload AS jsonb), :link
FROM outbreak_alerts a
JOIN users u ON u.tenant_id = a.tenant_id AND u.role IN ('FARMER', 'DEMO_FARMER')
WHERE a.id = CAST(:alert AS uuid)
  AND EXISTS (SELECT 1 FROM scans s WHERE s.user_id = u.id AND s.tenant_id = a.tenant_id
              AND s.region_code = a.region_code AND s.created_at >= :since)
  AND (SELECT c.granted FROM consents c WHERE c.user_id = u.id AND c.purpose = 'push_alerts'
       ORDER BY c.created_at DESC LIMIT 1) IS TRUE
RETURNING user_id
"""


def push_endpoint_allowed(endpoint: str) -> bool:
    parts = urlsplit(endpoint)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host or parts.username or parts.port not in (None, 443):
        return False
    return any(host == h or (h.startswith(".") and host.endswith(h)) for h in PUSH_HOSTS)


class AlertNotifier:
    def __init__(self, settings: Settings, engine: AsyncEngine) -> None:
        self.s = settings
        self.engine = engine

    @property
    def push_enabled(self) -> bool:
        if not (self.s.vapid_public_key and self.s.vapid_private_key and self.s.vapid_subject):
            return False
        try:
            importlib.import_module("pywebpush")
        except ImportError:
            return False
        return True

    # --- fan-out --------------------------------------------------------------------------------
    async def fan_out(self, alert_id: str) -> int:
        """Notify once. Returns how many farmers got an in-app notification (0 if already done or
        the alert is not approved)."""
        if not _UUID.fullmatch(alert_id):
            return 0
        async with system_scope(self.engine) as db:
            alert = (
                (
                    await db.execute(
                        text(
                            "UPDATE outbreak_alerts SET notified_at = now() "
                            "WHERE id = CAST(:i AS uuid) AND status = 'approved' "
                            "AND notified_at IS NULL RETURNING *"
                        ),
                        {"i": alert_id},
                    )
                )
                .mappings()
                .first()
            )
            if alert is None:
                return 0
            payload = {
                "alert_id": alert_id,
                "disease": alert["disease"],
                "region_code": alert["region_code"],
                "case_count": alert["case_count"],
                "risk_band": alert["risk_band"],
                "message_bn": alert["message_bn"],
                "message_en": alert["message_en"],
                "unverified": True,
                "synthetic": bool(alert["synthetic"]),
            }
            rows = (
                await db.execute(
                    text(_RECIPIENTS_SQL),
                    {
                        "payload": json.dumps(payload, ensure_ascii=False),
                        "link": ALERT_LINK,
                        "alert": alert_id,
                        "since": utcnow() - RECENT,
                    },
                )
            ).all()
        recipients = [str(r[0]) for r in rows]
        log.info("alert_fan_out", alert_id=alert_id, in_app=len(recipients))
        if recipients and self.push_enabled:
            await self._push(recipients, payload)
        return len(recipients)

    async def _push(self, user_ids: list[str], payload: dict[str, Any]) -> None:
        """Best effort Web Push to the recipients' subscriptions (in-app delivery already done)."""
        webpush = importlib.import_module("pywebpush")
        body = json.dumps(
            {"title": "কাকতাড়ুয়া", "body": payload.get("message_bn") or "", "link": ALERT_LINK},
            ensure_ascii=False,
        )
        async with system_scope(self.engine) as db:
            subs = (
                (
                    await db.execute(
                        text(
                            "SELECT id, endpoint_enc, keys_enc FROM push_subscriptions "
                            "WHERE user_id::text = ANY(:u)"
                        ),
                        {"u": user_ids},
                    )
                )
                .mappings()
                .all()
            )
        for sub in subs:
            ok, gone = True, False
            try:
                key = self.s.secret_key
                endpoint = security.decrypt(key, PUSH_PURPOSE, sub["endpoint_enc"])
                keys = json.loads(security.decrypt(key, PUSH_PURPOSE, sub["keys_enc"]))
                # checked again at send time: the allow-list may have changed since subscribe
                if not push_endpoint_allowed(endpoint):
                    raise ValueError("push host not allowed")
                # pywebpush is blocking (requests); a thread keeps the event loop free
                await asyncio.to_thread(
                    webpush.webpush,
                    subscription_info={"endpoint": endpoint, "keys": keys},
                    data=body,
                    vapid_private_key=self.s.vapid_private_key,
                    vapid_claims={"sub": self.s.vapid_subject},
                    timeout=5,
                )
            except Exception as exc:
                ok = False
                status = getattr(getattr(exc, "response", None), "status_code", None)
                # 404/410: the browser dropped the subscription, so retrying is pointless (spec 924)
                gone = status in (404, 410)
                log.warning("push_failed", reason=type(exc).__name__, status=status)
            await self._record_push(str(sub["id"]), ok, gone=gone)

    async def _record_push(self, sub_id: str, ok: bool, *, gone: bool = False) -> None:
        async with system_scope(self.engine) as db:
            if ok:
                await db.execute(
                    text(
                        "UPDATE push_subscriptions SET failures = 0, last_success_at = now() "
                        "WHERE id = CAST(:i AS uuid)"
                    ),
                    {"i": sub_id},
                )
                return
            await db.execute(
                text(
                    "UPDATE push_subscriptions SET failures = failures + 1 "
                    "WHERE id = CAST(:i AS uuid)"
                ),
                {"i": sub_id},
            )
            await db.execute(
                text(
                    "DELETE FROM push_subscriptions WHERE id = CAST(:i AS uuid) AND failures >= :n"
                ),
                {"i": sub_id, "n": 1 if gone else MAX_PUSH_FAILURES},
            )

    # --- in-app list ------------------------------------------------------------------------------
    async def list_mine(self, p: Principal, limit: int = 30) -> dict[str, Any]:
        authorize(p, "me:read")
        ctx = db_context_for(p.user_id, p.role, p.region_codes)
        async with session_scope(self.engine, ctx) as db:
            rows = (
                (
                    await db.execute(
                        text(
                            "SELECT id, kind, payload, link_path, read_at, created_at "
                            "FROM notifications WHERE user_id = CAST(:u AS uuid) "
                            "ORDER BY created_at DESC LIMIT :n"
                        ),
                        {"u": p.user_id, "n": max(1, min(limit, 50))},
                    )
                )
                .mappings()
                .all()
            )
        items = [
            {
                "id": str(r["id"]),
                "kind": r["kind"],
                "payload": r["payload"],
                "link": r["link_path"],
                "read": r["read_at"] is not None,
                "created_at": r["created_at"].isoformat(),
            }
            for r in rows
        ]
        return {"notifications": items, "unread": sum(1 for i in items if not i["read"])}

    async def mark_read(self, p: Principal, notification_id: str) -> None:
        authorize(p, "me:read")
        if not _UUID.fullmatch(notification_id):
            raise AppError(404, "not_found")
        ctx = db_context_for(p.user_id, p.role, p.region_codes)
        async with session_scope(self.engine, ctx) as db:
            result = await db.execute(
                text(
                    "UPDATE notifications SET read_at = coalesce(read_at, now()) "
                    "WHERE id = CAST(:i AS uuid) AND user_id = CAST(:u AS uuid) RETURNING id"
                ),
                {"i": notification_id, "u": p.user_id},
            )
            if result.first() is None:
                raise AppError(404, "not_found")

    # --- push subscriptions ---------------------------------------------------------------------
    def vapid_key(self) -> dict[str, Any]:
        enabled = self.push_enabled
        return {"enabled": enabled, "public_key": self.s.vapid_public_key if enabled else None}

    async def subscribe(self, p: Principal, endpoint: str, p256dh: str, auth: str) -> None:
        authorize(p, "push:subscribe")
        if not self.push_enabled:
            raise AppError(409, "push_disabled")
        if len(endpoint) > 1000 or not push_endpoint_allowed(endpoint):
            raise AppError(422, "push_endpoint_invalid")
        if not (_B64URL.fullmatch(p256dh) and _B64URL.fullmatch(auth)):
            raise AppError(422, "push_keys_invalid")
        keys = json.dumps({"p256dh": p256dh, "auth": auth})
        ctx = db_context_for(p.user_id, p.role, p.region_codes)
        async with session_scope(self.engine, ctx) as db:
            await db.execute(
                text(
                    "INSERT INTO push_subscriptions (tenant_id, user_id, endpoint_hash, "
                    "endpoint_enc, keys_enc) VALUES (:t, CAST(:u AS uuid), :h, :e, :k) "
                    "ON CONFLICT (endpoint_hash) DO NOTHING"
                ),
                {
                    "t": p.tenant_id,
                    "u": p.user_id,
                    "h": security.hmac_hex(self.s.secret_key, "push", endpoint),
                    "e": security.encrypt(self.s.secret_key, PUSH_PURPOSE, endpoint),
                    "k": security.encrypt(self.s.secret_key, PUSH_PURPOSE, keys),
                },
            )

    async def unsubscribe(self, p: Principal, endpoint: str) -> None:
        authorize(p, "push:subscribe")
        ctx = db_context_for(p.user_id, p.role, p.region_codes)
        async with session_scope(self.engine, ctx) as db:
            await db.execute(
                text(
                    "DELETE FROM push_subscriptions WHERE endpoint_hash = :h "
                    "AND user_id = CAST(:u AS uuid)"
                ),
                {
                    "h": security.hmac_hex(self.s.secret_key, "push", endpoint[:1000]),
                    "u": p.user_id,
                },
            )
