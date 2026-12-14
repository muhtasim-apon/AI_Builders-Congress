"""Golden-set generation eval for the advice agent (Gantt P6 "golden generation eval runs"; D-054).

For every item of `app/data/golden_qa.json` (team-authored, not expert-reviewed) it runs the same
`ScanService.make_advice` the app uses, with the farmer's question, and records:
- `source`: llm | static_card | none;
- `validator_errors`: what `advice_validator.validate` rejects (must be empty, card or model);
- `cited_expected`: at least one of the item's expected fact-sheet passages is cited;
- `chemical_free`: no chemical recommendation (the KB has none; D-033).

Modes:
- default (offline): no network, the LLM is unavailable, so every answer is the verbatim static
  card. This proves the fallback path is grounded; it says nothing about the model.
- `--live`: calls the configured model (needs LLAMA_API_KEY + REDIS_URL in the environment;
  counts against the daily cap). Numbers are written only from what actually ran.

Writes `runs/eval/golden-<UTC date>-<mode>.json` and prints a short summary. Exit code 1 if any
answer fails the validator, misses every expected source, or carries a chemical.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # run as a plain script too

from app.core.config import Settings
from app.domain import advice_validator, kb_search
from app.services.llm import LlamaService, LlmReply, LlmUnavailableError
from app.services.scans import ScanService

GOLDEN = Path(__file__).resolve().parents[1] / "app" / "data" / "golden_qa.json"
OUT_DIR = Path(__file__).resolve().parents[2] / "runs" / "eval"


class OfflineLlm:
    """Stands in for the model with no network: every call is 'unavailable'."""

    model = "offline"

    async def advice(self, *args: Any, **kwargs: Any) -> LlmReply:
        raise LlmUnavailableError("offline")


def load_golden(path: Path = GOLDEN) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    items = data.get("items")
    if not isinstance(items, list) or not items:
        raise ValueError("golden set has no items")
    for item in items:
        for key in ("id", "disease", "question_bn", "expect_any"):
            if key not in item:
                raise ValueError(f"golden item missing {key!r}")
    return data


async def evaluate(service: ScanService, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in items:
        disease = item["disease"]
        if disease not in service.kb.diseases:
            rows.append({"id": item["id"], "disease": disease, "error": "unknown_disease"})
            continue
        advice, citations, source = await service.make_advice(
            disease, question=item["question_bn"], from_photo=False
        )
        hits = kb_search.search(service.kb.chunks, disease=disease, k=kb_search.MAX_K)
        retrieved = {h.chunk.id: h.chunk.text for h in hits}
        errors = advice_validator.validate(advice, retrieved) if advice else ["no_advice"]
        rows.append(
            {
                "id": item["id"],
                "disease": disease,
                "source": source,
                "validator_errors": errors,
                "cited_expected": bool(set(citations) & set(item["expect_any"])),
                "chemical_free": advice.get("chemical") in (None, "", {}),
                "steps": len(advice.get("steps_bn") or []),
            }
        )
    return rows


def summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    ok = [r for r in rows if "error" not in r]
    return {
        "items": n,
        "by_source": {
            s: sum(1 for r in ok if r["source"] == s) for s in ("llm", "static_card", "none")
        },
        "validator_failures": sum(1 for r in ok if r["validator_errors"]),
        "cited_expected": sum(1 for r in ok if r["cited_expected"]),
        "chemical_free": sum(1 for r in ok if r["chemical_free"]),
        "errors": n - len(ok),
    }


def passed(summary: dict[str, Any]) -> bool:
    n = summary["items"]
    return (
        summary["errors"] == 0
        and summary["validator_failures"] == 0
        and summary["cited_expected"] == n
        and summary["chemical_free"] == n
    )


async def run(live: bool, out_dir: Path = OUT_DIR) -> tuple[dict[str, Any], Path]:
    golden = load_golden()
    llm: Any
    redis = None
    if live:
        from redis.asyncio import Redis  # local import: offline runs need no Redis

        settings = Settings()
        redis = Redis.from_url(settings.redis_url) if settings.redis_url else None
        llm = LlamaService(settings, redis)
        if not llm.configured:
            raise SystemExit("--live needs LLAMA_API_KEY and ADVICE_MODE=live")
    else:
        llm = OfflineLlm()
    service = ScanService(engine=None, llm=llm, max_upload_mb=5)  # type: ignore[arg-type]
    try:
        rows = await evaluate(service, golden["items"])
    finally:
        if live:
            await llm.aclose()
            if redis is not None:
                await redis.aclose()
    summary = summarise(rows)
    mode = "live" if live else "offline"
    report = {
        "golden_version": golden.get("version"),
        "label": golden.get("label"),
        "mode": mode,
        "model": llm.settings.llm_model if live else "offline",
        "run_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "summary": summary,
        "passed": passed(summary),
        "rows": rows,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"golden-{datetime.now(UTC).date().isoformat()}-{mode}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report, out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--live", action="store_true", help="call the configured model")
    args = parser.parse_args(argv)
    report, out = asyncio.run(run(args.live))
    s = report["summary"]
    sys.stdout.write(
        f"golden {report['mode']}: {s['items']} items, sources {s['by_source']}, "
        f"validator failures {s['validator_failures']}, cited expected {s['cited_expected']}, "
        f"chemical-free {s['chemical_free']} -> {'PASS' if report['passed'] else 'FAIL'}\n"
        f"wrote {out}\n"
    )
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
