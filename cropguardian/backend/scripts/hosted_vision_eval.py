"""Measure the HOSTED vision model through the app's own path (handoff T1).

Each held-out test photo of `ml/configs/split_v1.csv` (public datasets D1 + D2 only, never a farmer
photo) goes through `process_image` (re-encode, EXIF stripped), `LlamaService.vision` (vision_v2
prompt, daily call cap and budget in Redis respected) and `decision.decide`, exactly as a scan does.
`--ood-dir` adds out-of-distribution pictures (drawings, other leaves, blur, dark): the right
answer for every one of them is "not sure".

Usage (needs LLAMA_API_KEY, ADVICE_MODE=live and Redis, as the API does):
  python scripts/hosted_vision_eval.py --limit 20            # at most 20 photos per class
  python scripts/hosted_vision_eval.py --limit 20 --ood-dir ../ml/data/ood
Writes ml/reports/eval/hosted-vision-<YYYY-MM-DD>.json with the commit and the split's SHA-256.
Stops (and still writes what it has, marked partial) when the daily cap or budget is reached.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import json
import subprocess
import sys
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.errors import AppError  # noqa: E402
from app.domain import decision  # noqa: E402
from app.services.llm import LlmUnavailableError  # noqa: E402
from app.services.scans import load_kb, process_image  # noqa: E402

# dataset label -> what a correct app answer is. Narrow brown spot is not in the BRRI knowledge
# base, so the honest app answer for it is "not sure" (unknown disease), never another disease.
EXPECTED = {
    "healthy": "healthy",
    "bacterial_leaf_blight": "bacterial_leaf_blight",
    "brown_spot": "brown_spot",
    "blast": "rice_blast",
    "sheath_blight": "sheath_blight",
    "tungro": "tungro",
    "narrow_brown_spot": "not_sure",
    "ood": "not_sure",
}
STOP = frozenset({"daily_cap", "daily_budget", "not_configured"})
Vision = Callable[[bytes], Awaitable[Any]]


def answer(result: decision.Decision) -> str:
    if result.status == "diagnosed":
        return result.disease or "not_sure"
    return result.status  # healthy | not_sure


def select(split: Path, limit: int) -> list[tuple[str, str, str]]:
    """(dataset, path, label) of test rows, at most `limit` per label, in file order."""
    if limit < 1:
        raise ValueError("limit must be >= 1")
    taken: dict[str, int] = {}
    rows = []
    with split.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            if row["split"] != "test" or row["label"] not in EXPECTED:
                continue
            if taken.get(row["label"], 0) < limit:
                taken[row["label"]] = taken.get(row["label"], 0) + 1
                rows.append((row["dataset"], row["path"], row["label"]))
    return rows


async def run(
    items: list[tuple[str, Path]], vision: Vision, codes: frozenset[str], max_bytes: int
) -> tuple[list[dict[str, Any]], str | None]:
    """Score each (label, image path). Returns the rows and why it stopped early (or None)."""
    out: list[dict[str, Any]] = []
    for label, path in items:
        try:
            processed = process_image(path.read_bytes(), max_bytes)
        except AppError as exc:
            out.append({"label": label, "answer": "not_sure", "band": None, "reason": exc.code})
            continue
        if processed.quality_issue is not None:
            result = decision.Decision(status="not_sure", reason="poor_image")
        else:
            try:
                reply = await vision(processed.jpeg)
                result = decision.decide(reply.data, codes)
            except LlmUnavailableError as exc:
                if exc.reason in STOP:
                    return out, exc.reason
                result = decision.Decision(status="not_sure", reason="model_error")
        out.append(
            {"label": label, "answer": answer(result), "band": result.band, "reason": result.reason}
        )
    return out, None


def score(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Accuracy against EXPECTED, macro-F1 over the labels present, per-label recall, confusion,
    abstain rate, accuracy when the app did answer, and accuracy per confidence band."""
    labels = sorted({r["label"] for r in rows})
    if not labels:
        raise ValueError("nothing to score")
    want = [EXPECTED[r["label"]] for r in rows]
    got = [r["answer"] for r in rows]
    correct = [w == g for w, g in zip(want, got, strict=True)]
    classes = sorted(set(want))
    f1s = []
    for c in classes:
        tp = sum(w == c and g == c for w, g in zip(want, got, strict=True))
        fp = sum(w != c and g == c for w, g in zip(want, got, strict=True))
        fn = sum(w == c and g != c for w, g in zip(want, got, strict=True))
        f1s.append(0.0 if tp == 0 else 2 * tp / (2 * tp + fp + fn))
    answered = [ok for ok, g in zip(correct, got, strict=True) if g != "not_sure"]
    bands: dict[str, dict[str, int]] = {}
    for r, ok in zip(rows, correct, strict=True):
        if r["band"]:
            b = bands.setdefault(r["band"], {"n": 0, "correct": 0})
            b["n"] += 1
            b["correct"] += int(ok)
    confusion: dict[str, dict[str, int]] = {}
    for r in rows:
        confusion.setdefault(r["label"], {}).setdefault(r["answer"], 0)
        confusion[r["label"]][r["answer"]] += 1
    n = len(rows)
    return {
        "n": n,
        "n_per_label": {lab: sum(r["label"] == lab for r in rows) for lab in labels},
        "accuracy": round(sum(correct) / n, 4),
        "macro_f1": round(sum(f1s) / len(f1s), 4),
        "recall_per_label": {
            lab: round(
                sum(ok for r, ok in zip(rows, correct, strict=True) if r["label"] == lab)
                / sum(r["label"] == lab for r in rows),
                4,
            )
            for lab in labels
        },
        "abstain_rate": round(sum(g == "not_sure" for g in got) / n, 4),
        "accuracy_when_answered": round(sum(answered) / len(answered), 4) if answered else None,
        "n_answered": len(answered),
        "by_band": bands,
        "confusion": confusion,
    }


def commit() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


async def _main(args: argparse.Namespace) -> int:
    from app.core.config import get_settings
    from app.core.redis import make_redis
    from app.services.llm import LlamaService

    settings = get_settings()
    redis = make_redis(settings)
    llm = LlamaService(settings, redis)
    if not llm.configured:
        sys.stderr.write("hosted_vision_eval: no model key or ADVICE_MODE is not live\n")
        return 2
    items = [(lab, args.images / ds / p) for ds, p, lab in select(args.split, args.limit)]
    if args.ood_dir:
        ood = sorted(p for p in args.ood_dir.iterdir() if p.is_file())[: args.limit]
        items += [("ood", p) for p in ood]
    try:
        rows, stopped = await run(
            items, llm.vision, load_kb().disease_codes, settings.max_upload_mb * 1024 * 1024
        )
    finally:
        if redis is not None:
            await redis.aclose()
    if not rows:
        sys.stderr.write(f"hosted_vision_eval: nothing scored (stopped: {stopped})\n")
        return 1
    now = datetime.now(UTC)
    report = {
        "generated_at": now.isoformat(timespec="seconds"),
        "commit": commit(),
        "split": args.split.name,
        "split_sha256": hashlib.sha256(args.split.read_bytes()).hexdigest(),
        "limit_per_label": args.limit,
        "model": settings.llm_model,
        "path": "process_image -> LlamaService.vision (vision_v2) -> decision.decide",
        "partial": stopped is not None,
        "stopped": stopped,
        "data": "public datasets D1 + D2, held-out test split; no farmer photos",
        **score(rows),
    }
    out = args.out or ROOT / "ml" / "reports" / "eval" / f"hosted-vision-{now:%Y-%m-%d}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    sys.stdout.write(f"hosted_vision_eval: wrote {out} ({report['n']} photos)\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--limit", type=int, required=True, help="photos per label (budget guard)")
    ap.add_argument("--split", type=Path, default=ROOT / "ml" / "configs" / "split_v1.csv")
    ap.add_argument("--images", type=Path, default=ROOT / "ml" / "data" / "processed")
    ap.add_argument("--ood-dir", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=None)
    return asyncio.run(_main(ap.parse_args(argv)))


if __name__ == "__main__":
    sys.exit(main())
