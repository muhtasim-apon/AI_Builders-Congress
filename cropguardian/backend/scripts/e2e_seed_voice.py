"""Local E2E fixture for the voice journeys (plan.md P8). Development/test databases only.

Scans are diagnosed by the hosted model, which local runs do not call, so the "speech + photo"
journey needs a ready scan: one SIMULATED, medium-confidence brown spot scan for the demo farmer.
Idempotent (fixed idempotency key). Prints the scan id on stdout.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text

from app.core.config import get_settings
from app.db.session import make_engine, system_scope
from app.services.demo import DEMO_USERS, seed_demo_users

KEY = "e2e-voice-photo-brown-spot"


async def main() -> int:
    settings = get_settings()
    if settings.is_production or os.environ.get("RENDER") or settings.cg_env != "test":
        sys.stderr.write("refused: CG_ENV=test on a local database only\n")
        return 2
    farmer = DEMO_USERS["DEMO_FARMER"][0]
    engine = make_engine(settings)
    try:
        await seed_demo_users(engine)
        async with system_scope(engine) as db:
            await db.execute(
                text(
                    "INSERT INTO scans (tenant_id, user_id, idempotency_key, image_sha256, "
                    "region_code, status, crop, disease, confidence_band, synthetic) VALUES "
                    "('demo', CAST(:u AS uuid), :k, :h, 'BD-C', 'diagnosed', 'rice', 'brown_spot', "
                    "'medium', true) ON CONFLICT (user_id, idempotency_key) DO NOTHING"
                ),
                {"u": farmer, "k": KEY, "h": hashlib.sha256(KEY.encode()).hexdigest()},
            )
            scan_id = (
                await db.execute(
                    text(
                        "SELECT id::text FROM scans WHERE user_id = CAST(:u AS uuid) "
                        "AND idempotency_key = :k"
                    ),
                    {"u": farmer, "k": KEY},
                )
            ).scalar_one()
    finally:
        await engine.dispose()
    sys.stdout.write(f"{scan_id}\n")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
