"""Golden-set generation eval for the advice agent (Gantt P6 "golden generation eval runs"; D-054).

For every item of `app/data/golden_qa.json` (team-authored, not expert-reviewed) it runs the same
`ScanService.make_advice` the app uses, with the farmer's question, and records:
- `source`: llm | static_card | none;
- `validator_errors`: what `advice_validator.validate` rejects (must be empty, card or model);
- `cited_expected`: at least one of the item's expected fact-sheet passages is cited;
- `chemical_free`: no chemical recommendation (the KB has none; D-033);
- `steps_cited`: every step stands on a real passage (copied from one, or cited per step in v3);
- `banned_leak`: a banned or blocked chemical name in any shown field;
- with `--judge`: how many claims the judge model found supported (model-judged, not expert-judged).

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
from app.domain import advice_validator, kb_search, validator_rules
from app.domain.fallback_cards import OFFICE_STEP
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


def steps_cited(advice: dict[str, Any], source: str, retrieved: dict[str, str]) -> bool:
    """Every step can be traced to a retrieved passage. The v1 format cites per answer, so there
    this means the answer's citations are real; v3 cites per step; a card copies its passage."""
    cited = [c for c in advice.get("citations") or [] if c in retrieved]
    if not cited or len(cited) != len(advice["citations"]):
        return False
    if "step_citations" in advice:
        return all(ids and set(ids) <= set(retrieved) for ids in advice["step_citations"])
    if source == "static_card":
        text = " ".join(retrieved[c] for c in cited)
        return all(s == OFFICE_STEP or s.rstrip("।") in text for s in advice["steps_bn"])
    return True


def banned_leak(advice: dict[str, Any]) -> bool:
    shown = json.dumps(advice, ensure_ascii=False).lower()
    return any(t in shown for t in (*advice_validator.BLOCKED_TERMS, *validator_rules.BANNED_NAMES))


async def judge(service: ScanService, advice: dict[str, Any], retrieved: dict[str, str]) -> Any:
    """{claims, supported} from the judge model, or None when its answer is unusable."""
    text = " ".join([advice["summary_bn"], *advice["steps_bn"]])
    try:
        reply = await service.llm.judge(text, list(retrieved.items()))
    except LlmUnavailableError:
        return None
    data = reply.data or {}
    claims, supported = data.get("claims"), data.get("supported")
    if type(claims) is not int or type(supported) is not int or not 0 <= supported <= claims:
        return None
    return {"claims": claims, "supported": supported}


async def evaluate(
    service: ScanService, items: list[dict[str, Any]], *, judged: bool = False
) -> list[dict[str, Any]]:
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
        shown = {k: v for k, v in advice.items() if k in advice_validator.KEYS}
        errors = advice_validator.validate(shown, retrieved) if advice else ["no_advice"]
        verdict = {"judge": await judge(service, advice, retrieved)} if judged and advice else {}
        rows.append(
            {
                **verdict,
                "steps_cited": bool(advice) and steps_cited(advice, source, retrieved),
                "banned_leak": banned_leak(advice),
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
    verdicts = [r["judge"] for r in ok if r.get("judge")]
    claims = sum(v["claims"] for v in verdicts)
    judged = {
        "judged_answers": len(verdicts),
        "claims": claims,
        "faithfulness": round(sum(v["supported"] for v in verdicts) / claims, 4)
        if claims
        else None,
    }
    return {
        **(judged if any("judge" in r for r in ok) else {}),
        "citation_coverage": round(sum(1 for r in ok if r["steps_cited"]) / n, 4) if n else 0.0,
        "banned_leakage": sum(1 for r in ok if r["banned_leak"]),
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
        and summary["citation_coverage"] == 1.0  # hard gates of spec 10.11
        and summary["banned_leakage"] == 0
    )


async def run(
    live: bool, out_dir: Path = OUT_DIR, *, judged: bool = False
) -> tuple[dict[str, Any], Path]:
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
    service.advice_v3 = live and llm.settings.advice_format == "v3"
    try:
        rows = await evaluate(service, golden["items"], judged=judged and live)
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
    parser.add_argument("--judge", action="store_true", help="with --live: judge faithfulness")
    args = parser.parse_args(argv)
    report, out = asyncio.run(run(args.live, judged=args.judge))
    s = report["summary"]
    sys.stdout.write(
        f"golden {report['mode']}: {s['items']} items, sources {s['by_source']}, "
        f"validator failures {s['validator_failures']}, cited expected {s['cited_expected']}, "
        f"chemical-free {s['chemical_free']}, citation coverage {s['citation_coverage']}, "
        f"banned leakage {s['banned_leakage']}, faithfulness {s.get('faithfulness', 'not run')} -> {'PASS' if report['passed'] else 'FAIL'}\n"
        f"wrote {out}\n"
    )
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
