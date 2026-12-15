"""Demo simulation runner (Gantt P8 "simulation core + scenarios S1-S4 + runner + SSE"; D-055).

Writes SIMULATED scans (`synthetic = true`, `sim_run = <run id>`) for the demo farmer in the DEMO
tenant only, then runs the same outbreak rule real scans use, so a demo shows the real path:
reports -> cluster -> draft -> reviewer approval -> farmer notification. A real-tenant admin is
refused (404, like the rest of the admin area); nothing here can touch real data.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.authz import Principal, authorize
from app.core.clock import utcnow
from app.core.errors import AppError
from app.db.session import system_scope
from app.domain import kb_search, simulation
from app.services import events
from app.services.demo import DEMO_USERS
from app.services.scans import ScanService

DEMO_FARMER_ID = DEMO_USERS["DEMO_FARMER"][0]
_RUN = re.compile(r"^S[1-4]-[0-9a-f]{8}$")
# The demo admin is no longer public (services/demo.py), but the cap stays as defence in depth:
# stored simulation data is capped globally (not only per user): at most this many runs exist at
# once; "clear" frees the space.
MAX_ACTIVE_RUNS = 20
_LOCK = 0x5C51_0006  # pg advisory lock id: serialises the cap check with the insert


class SimulationService:
    def __init__(self, engine: AsyncEngine, scans: ScanService) -> None:
        self.engine = engine
        self.scans = scans

    def _demo_admin(self, p: Principal | None) -> Principal:
        authorize(p, "simulation:run")  # 401 / 404 for non-admins
        if p is None or p.tenant_id != "demo":
            raise AppError(404, "not_found")  # real tenant: the simulator does not exist for you
        return p

    def scenarios(self, p: Principal | None) -> list[dict[str, Any]]:
        self._demo_admin(p)
        return [
            {
                "code": s.code,
                "title_en": s.title_en,
                "title_bn": s.title_bn,
                "reports": sum(n for _d, _r, n in s.groups),
                "expected_drafts": s.expected_drafts,
            }
            for s in simulation.SCENARIOS.values()
        ]

    async def run(
        self,
        p: Principal | None,
        scenario: str,
        seed: int,
        *,
        request_id: str = "",
        ip_hash: str = "",
    ) -> dict[str, Any]:
        p = self._demo_admin(p)
        if scenario not in simulation.SCENARIOS:
            raise AppError(404, "not_found")
        if not 0 <= seed < 2**32:
            raise AppError(422, "seed_invalid")
        rid = simulation.run_id(scenario, seed)
        reports = simulation.generate(scenario, seed, utcnow())
        async with system_scope(self.engine) as db:
            seeded = (
                await db.execute(
                    text("SELECT 1 FROM users WHERE id = CAST(:u AS uuid) AND tenant_id = 'demo'"),
                    {"u": DEMO_FARMER_ID},
                )
            ).first()
            if seeded is None:
                raise AppError(409, "demo_not_seeded")
            await db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _LOCK})
            if (
                await db.execute(text("SELECT 1 FROM scans WHERE sim_run = :r LIMIT 1"), {"r": rid})
            ).first():
                raise AppError(409, "simulation_already_run")
            active = (
                await db.execute(
                    text(
                        "SELECT count(DISTINCT sim_run) FROM scans "
                        "WHERE tenant_id = 'demo' AND sim_run IS NOT NULL"
                    )
                )
            ).scalar_one()
            if int(active) >= MAX_ACTIVE_RUNS:
                raise AppError(409, "simulation_limit")
            for i, report in enumerate(reports):
                card = (
                    self.scans.static_card(
                        report.disease,
                        kb_search.search(self.scans.kb.chunks, disease=report.disease),
                    )
                    if report.disease
                    else self.scans.healthy_card()
                )
                await db.execute(
                    text(
                        "INSERT INTO scans (tenant_id, user_id, idempotency_key, image_sha256, "
                        "region_code, status, crop, disease, confidence_band, advice, citations, "
                        "advice_source, synthetic, sim_run, created_at) VALUES ('demo', "
                        "CAST(:u AS uuid), :k, :h, :r, :st, 'rice', :d, :cb, "
                        "CAST(:adv AS jsonb), :cites, 'static_card', true, :run, :at)"
                    ),
                    {
                        "u": DEMO_FARMER_ID,
                        "k": f"sim-{rid}-{i:03d}",
                        "h": hashlib.sha256(f"{rid}:{i}".encode()).hexdigest(),
                        "r": report.region_code,
                        "st": "diagnosed" if report.disease else "healthy",
                        "d": report.disease,
                        "cb": "high" if report.disease else None,
                        "adv": json.dumps(card, ensure_ascii=False),
                        "cites": card["citations"],
                        "run": rid,
                        "at": report.at,
                    },
                )
            await events.record(
                db,
                action="simulation.run",
                actor_id=p.user_id,
                actor_role=p.role,
                tenant_id="demo",
                object_type="simulation",
                object_id=rid,
                request_id=request_id,
                ip_hash=ip_hash,
                after={"scenario": scenario, "reports": len(reports)},
            )
        drafts: list[str] = []
        for disease, region in sorted({(r.disease, r.region_code) for r in reports if r.disease}):
            drafts += await self.scans.refresh_outbreak("demo", disease, region)
        return {
            "run_id": rid,
            "scenario": scenario,
            "reports": len(reports),
            "draft_ids": sorted(set(drafts)),
            "expected_drafts": simulation.SCENARIOS[scenario].expected_drafts,
            "synthetic": True,
        }

    async def status(self, p: Principal | None, rid: str) -> dict[str, Any]:
        """Progress of one run: its reports and the demo alerts of its (disease, division) pairs."""
        self._demo_admin(p)
        if not _RUN.fullmatch(rid):
            raise AppError(404, "not_found")
        async with system_scope(self.engine) as db:
            pairs = (
                await db.execute(
                    text(
                        "SELECT disease, region_code, count(*) FROM scans WHERE sim_run = :r "
                        "AND tenant_id = 'demo' GROUP BY disease, region_code"
                    ),
                    {"r": rid},
                )
            ).all()
            if not pairs:
                raise AppError(404, "not_found")
            alerts = (
                (
                    await db.execute(
                        text(
                            "SELECT id, disease, region_code, status, case_count, risk_band, "
                            "notified_at FROM outbreak_alerts WHERE tenant_id = 'demo' "
                            "AND (disease, region_code) IN "
                            "(SELECT DISTINCT disease, region_code FROM scans WHERE sim_run = :r "
                            "AND disease IS NOT NULL) ORDER BY created_at"
                        ),
                        {"r": rid},
                    )
                )
                .mappings()
                .all()
            )
        return {
            "run_id": rid,
            "reports": sum(int(n) for _d, _r, n in pairs),
            "alerts": [
                {
                    "id": str(a["id"]),
                    "disease": a["disease"],
                    "region_code": a["region_code"],
                    "status": a["status"],
                    "case_count": a["case_count"],
                    "risk_band": a["risk_band"],
                    "notified": a["notified_at"] is not None,
                }
                for a in alerts
            ],
            "synthetic": True,
        }

    async def clear(
        self, p: Principal | None, *, request_id: str = "", ip_hash: str = ""
    ) -> dict[str, int]:
        """Remove every simulated scan and every demo-tenant alert (demo data only)."""
        p = self._demo_admin(p)
        async with system_scope(self.engine) as db:
            scans = (
                await db.execute(
                    text("DELETE FROM scans WHERE tenant_id = 'demo' AND sim_run IS NOT NULL")
                )
            ).rowcount
            alerts = (
                await db.execute(text("DELETE FROM outbreak_alerts WHERE tenant_id = 'demo'"))
            ).rowcount
            await db.execute(
                text(
                    "DELETE FROM notifications WHERE tenant_id = 'demo' AND kind = 'outbreak_alert'"
                )
            )
            await events.record(
                db,
                action="simulation.clear",
                actor_id=p.user_id,
                actor_role=p.role,
                tenant_id="demo",
                object_type="simulation",
                request_id=request_id,
                ip_hash=ip_hash,
                after={"scans": scans, "alerts": alerts},
            )
        return {"scans": int(scans or 0), "alerts": int(alerts or 0)}
