"""Retrieval eval over the golden set (spec 10.11; DECISIONS D-060).

    python -m app.rag.golden eval                       # in-memory legacy search only
    python -m app.rag.golden eval --db [--write]        # + keyword_only and hybrid over Postgres

Two settings per retriever, always reported together:
- `known_disease`: the disease filter is on, as in the app (a diagnosis comes first). Each disease
  has only 4-5 chunks, so Recall@8 is easy here; MRR says whether the right passage is first.
- `open`: no disease is given, only the question. Harder, and NOT how the app calls retrieval.

`--db` needs DATABASE_URL with the KB loaded, EMBEDDINGS_MODE=hybrid and EMBEDDER_DIR. `--write`
saves `runs/eval/retrieval-<UTC date>.json`. Numbers describe team-authored questions over 39
chunks; they say nothing about advice quality or field outcomes.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
from collections.abc import Awaitable, Callable, Iterable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from app.domain import kb_search, rag_fusion

ROOT = Path(__file__).resolve().parents[3]
GOLDEN = ROOT / "kb" / "golden" / "golden_qa.yaml"
OUT_DIR = ROOT / "runs" / "eval"
TYPES = frozenset({"symptom", "cause", "overview", "prevention", "action"})
STYLES = frozenset({"bn", "banglish", "en"})
LABEL = "team-authored, not expert-validated"
TARGET_RECALL_AT_8 = 0.90
Ranker = Callable[[dict[str, Any], bool], Awaitable[Sequence[str]]]


def load_golden(path: Path = GOLDEN, *, chunk_ids: Iterable[str] | None = None) -> dict[str, Any]:
    """Validated golden set; ValueError on any malformed item or unknown chunk id."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("label") != LABEL:
        raise ValueError("golden set must carry the team-authored label")
    items = data.get("items")
    if not isinstance(items, list) or not items:
        raise ValueError("golden set has no items")
    known = None if chunk_ids is None else set(chunk_ids)
    seen: set[str] = set()
    for item in items:
        iid = item.get("id")
        if not iid or iid in seen:
            raise ValueError(f"missing or duplicate id: {iid!r}")
        seen.add(iid)
        if not str(item.get("question", "")).strip() or not item.get("relevant"):
            raise ValueError(f"{iid}: question and relevant are required")
        if item.get("type") not in TYPES or item.get("style") not in STYLES:
            raise ValueError(f"{iid}: bad type or style")
        if known is not None and set(item["relevant"]) - known:
            raise ValueError(f"{iid}: unknown chunk id")
    return data


async def score(items: Sequence[dict[str, Any]], rank: Ranker, *, known: bool) -> dict[str, Any]:
    """Mean metrics plus the items whose relevant passages were not all in the top 8."""
    rows = []
    for item in items:
        ids = list(await rank(item, known))
        rel = item["relevant"]
        rows.append(
            {
                "id": item["id"],
                "style": item["style"],
                "type": item["type"],
                "recall8": rag_fusion.recall_at(ids, rel, 8),
                "hit3": rag_fusion.hit_at(ids, rel, 3),
                "rr8": rag_fusion.reciprocal_rank(ids, rel, 8),
            }
        )

    def mean(key: str, subset: list[dict[str, Any]]) -> float:
        return round(sum(r[key] for r in subset) / len(subset), 4)

    def split(field: str, values: frozenset[str]) -> dict[str, Any]:
        return {
            v: {"n": len(sub), "recall_at_8": mean("recall8", sub), "mrr_at_8": mean("rr8", sub)}
            for v in sorted(values)
            if (sub := [r for r in rows if r[field] == v])
        }

    return {
        "n": len(rows),
        "recall_at_8": mean("recall8", rows),
        "hit_at_3": mean("hit3", rows),
        "mrr_at_8": mean("rr8", rows),
        "by_style": split("style", STYLES),
        "by_type": split("type", TYPES),
        "incomplete_at_8": [r["id"] for r in rows if r["recall8"] < 1.0],
    }


def legacy_ranker(chunks: Sequence[kb_search.Chunk]) -> Ranker:
    async def rank(item: dict[str, Any], known: bool) -> list[str]:
        hits = kb_search.search(
            chunks, disease=item["disease"] if known else None, question=item["question"]
        )
        return [h.chunk.id for h in hits]

    return rank


async def _db_report(data: dict[str, Any], diseases: dict[str, dict[str, str]]) -> dict[str, Any]:
    from app.core.config import get_settings
    from app.db.session import make_engine
    from app.rag import embedder
    from app.rag.retriever import Retrieval, Retriever

    settings = get_settings()
    if embedder.get_embedder(settings) is None:
        raise SystemExit(f"hybrid eval needs the model: {embedder.embedder_status()}")
    engine = make_engine(settings)

    def ranker(retriever: Retriever, cap: int, gates: list[Retrieval] | None = None) -> Ranker:
        async def rank(item: dict[str, Any], known: bool) -> list[str]:
            names = diseases[item["disease"]] if known else {"bn": "", "en": ""}
            found = await retriever.retrieve(
                disease=item["disease"] if known else None,
                disease_bn=names["bn"],
                disease_en=names["en"],
                question=item["question"],
                max_per_page=cap,
            )
            if gates is not None:
                gates.append(found)
            return found.ids

        return rank

    out: dict[str, Any] = {}
    try:
        hybrid = Retriever(engine, settings, min_cosine=0.0)
        keyword = Retriever(engine, settings, min_cosine=0.0, embedder_getter=lambda _s: None)
        for cap in (rag_fusion.SPEC_MAX_PER_PAGE, rag_fusion.MAX_PER_PAGE):
            for name, retriever in (("keyword_only", keyword), ("hybrid", hybrid)):
                out[f"{name}_max{cap}_per_page"] = {
                    "known_disease": await score(data["items"], ranker(retriever, cap), known=True),
                    "open": await score(data["items"], ranker(retriever, cap), known=False),
                }
        on: list[Retrieval] = []
        await score(data["items"], ranker(hybrid, rag_fusion.MAX_PER_PAGE, on), known=False)
        off = [await hybrid.retrieve(disease=None, question=q) for q in data.get("off_topic", [])]
        out["best_cosine_open"] = {
            "golden": _spread([r.gate.best_cosine for r in on]),
            "off_topic": _spread([r.gate.best_cosine for r in off]),
        }
    finally:
        await engine.dispose()
    return out


def _spread(values: Sequence[float | None]) -> dict[str, Any]:
    got = sorted(v for v in values if v is not None)
    if not got:
        return {"n": 0}
    return {"n": len(got), "min": round(got[0], 4), "max": round(got[-1], 4)}


def _commit() -> str:
    def git(*args: str) -> str:
        return subprocess.run(  # noqa: S603
            ["git", *args],  # noqa: S607 - developer tool, git from PATH
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    try:
        dirty = git("status", "--porcelain", "--", "backend/app", "kb/golden")
        return git("rev-parse", "HEAD") + ("+uncommitted" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


async def run_eval(*, db: bool) -> dict[str, Any]:
    from app.services.scans import load_kb

    kb = load_kb()
    data = load_golden(chunk_ids=kb.by_id())
    legacy = legacy_ranker(kb.chunks)
    results: dict[str, Any] = {
        "legacy": {
            "known_disease": await score(data["items"], legacy, known=True),
            "open": await score(data["items"], legacy, known=False),
        }
    }
    if db:
        results.update(await _db_report(data, kb.diseases))
    return {
        "label": data["label"],
        "golden_version": data["version"],
        "kb": kb.version,
        "commit": _commit(),
        "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "target_recall_at_8": TARGET_RECALL_AT_8,
        "note": "Team-authored questions over 39 chunks. Not advice quality, not field outcomes.",
        "results": results,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.rag.golden")
    sub = parser.add_subparsers(dest="cmd", required=True)
    ev = sub.add_parser("eval", help="retrieval metrics over the golden set")
    ev.add_argument("--db", action="store_true", help="also evaluate the Postgres retriever")
    ev.add_argument("--write", action="store_true", help="save runs/eval/retrieval-<date>.json")
    args = parser.parse_args(argv)
    report = asyncio.run(run_eval(db=args.db))
    body = json.dumps(report, ensure_ascii=False, indent=1)
    if args.write:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        path = OUT_DIR / f"retrieval-{datetime.now(UTC):%Y-%m-%d}.json"
        path.write_text(body + "\n", encoding="utf-8", newline="\n")
    sys.stdout.write(body + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
