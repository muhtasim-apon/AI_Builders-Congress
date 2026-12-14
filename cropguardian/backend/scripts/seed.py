"""Seed data (spec 19.7 `make seed`, `make seed-demo`). Idempotent.

Seeds the three demo users (tenant `demo`). With `--simulate S1` (S1-S4) it also runs one demo
outbreak scenario (SIMULATED, synthetic rows in the demo tenant only; DECISIONS D-055) so the
reviewer console has a draft to approve. The base catalogue lives in the migrations.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.authz import Principal
from app.core.config import get_settings
from app.core.errors import AppError
from app.db.session import make_engine
from app.domain import simulation
from app.services.demo import DEMO_USERS, seed_demo_users
from app.services.llm import LlamaService
from app.services.scans import ScanService
from app.services.simulation import SimulationService


def demo_admin() -> Principal:
    return Principal(
        user_id=DEMO_USERS["DEMO_ADMIN"][0],
        role="DEMO_ADMIN",
        tenant_id="demo",
        region_codes=(),
        session_id="seed-script",
        locale="bn",
        totp_verified=True,
        step_up=False,
    )


async def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="seed demo users (and optionally a simulation)")
    parser.add_argument("--simulate", choices=sorted(simulation.SCENARIOS))
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args(argv)
    settings = get_settings()
    engine = make_engine(settings)
    try:
        count = await seed_demo_users(engine)
        sys.stdout.write(f"demo users present: {count}\n")
        if args.simulate:
            llm = LlamaService(settings, None)  # never called: simulated scans need no model
            sim = SimulationService(engine, ScanService(engine, llm, settings.max_upload_mb))
            try:
                out = await sim.run(demo_admin(), args.simulate, args.seed)
                sys.stdout.write(
                    f"simulation {out['run_id']}: {out['reports']} SIMULATED reports, "
                    f"{len(out['draft_ids'])} draft alert(s) (expected {out['expected_drafts']})\n"
                )
            except AppError as exc:
                sys.stdout.write(f"simulation not run: {exc.code}\n")
            finally:
                await llm.aclose()
    finally:
        await engine.dispose()
    return 0 if count >= 3 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
