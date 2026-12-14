"""Fill the advice cache before a demo (spec 10.9): `python scripts/advice_warm.py [--run]`.

Without `--run` it only lists what it would do and calls nothing. With `--run` it asks for the main
advice of every disease through the same service as the app, so the daily call cap and the budget
apply. Needs LLAMA_API_KEY and the app's own REDIS_URL. Exit 1 if any disease ended on the card.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # run as a plain script too

from app.core.config import get_settings
from app.db.session import make_engine
from app.services.container import build_container
from app.services.scans import ScanService, load_kb


async def warm(service: ScanService, diseases: Sequence[str]) -> dict[str, str]:
    """disease -> where its advice came from (llm | static_card | none)."""
    return {d: (await service.make_advice(d))[2] for d in diseases}


async def _run(diseases: Sequence[str]) -> dict[str, str]:
    settings = get_settings()
    engine = make_engine(settings)
    container = build_container(settings, engine)
    try:
        if container.llm is None or not container.llm.configured or container.scans is None:
            raise SystemExit("--run needs LLAMA_API_KEY and ADVICE_MODE=live")
        if container.scans.cache is None:
            raise SystemExit("--run needs REDIS_URL: there is no cache to fill")
        return await warm(container.scans, diseases)
    finally:
        await container.close()
        await engine.dispose()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", action="store_true", help="call the model and fill the cache")
    args = parser.parse_args(argv)
    diseases = sorted(load_kb().diseases)
    if not args.run:
        sys.stdout.write(
            f"dry run: would ask for {len(diseases)} answers, at most {4 * len(diseases)} model "
            f"calls (one retry, one fallback model): {', '.join(diseases)}\n"
        )
        return 0
    result = asyncio.run(_run(diseases))
    for disease, source in result.items():
        sys.stdout.write(f"{disease}: {source}\n")
    return 0 if set(result.values()) == {"llm"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
