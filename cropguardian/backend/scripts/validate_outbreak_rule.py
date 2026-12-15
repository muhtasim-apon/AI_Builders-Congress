"""Outbreak rule vs the simulation scenarios (handoff T5). SIMULATED, not field data.

For every scenario S1-S4 and seeds 1..N, generate the reports, run `outbreak_rules.clusters` and
compare the drafts it raises with the clusters each scenario was designed to contain. Also re-runs
with other thresholds and windows, to show how sensitive the team-chosen values (3 reporters,
7 days, division) are. At the default values the check is partly circular: the scenarios were
written around that rule. It cannot validate the rule against real outbreaks.

Usage: python scripts/validate_outbreak_rule.py [--seeds 200]
Writes runs/eval/outbreak-rule-sim-<YYYY-MM-DD>.json with the commit hash.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.domain import outbreak_rules, simulation  # noqa: E402

DESIGNED_MIN = 3  # the scenarios' own definition of "a cluster" (fixed, independent of settings)
SETTINGS = [(m, w) for m in (2, 3, 4, 5) for w in (3, 7, 14)]


def designed(scenario: str) -> set[tuple[str, str]]:
    return {
        (d, r)
        for d, r, n in simulation.SCENARIOS[scenario].groups
        if d is not None and n >= DESIGNED_MIN
    }


def evaluate(seeds: int, min_cases: int, window_days: int, now: datetime) -> dict[str, Any]:
    """True/false positives and misses of drafts, summed over all scenarios and seeds."""
    if seeds < 1:
        raise ValueError("seeds must be >= 1")
    tp = fp = fn = 0
    for code in simulation.SCENARIOS:
        want = designed(code)
        for seed in range(1, seeds + 1):
            cases = [
                outbreak_rules.Case(r.disease, r.region_code, r.at)
                for r in simulation.generate(code, seed, now)
                if r.disease
            ]
            got = {
                (c.disease, c.region_code)
                for c in outbreak_rules.clusters(
                    cases, now, min_cases=min_cases, window=timedelta(days=window_days)
                )
            }
            tp += len(got & want)
            fp += len(got - want)
            fn += len(want - got)
    return {
        "min_cases": min_cases,
        "window_days": window_days,
        "drafts_correct": tp,
        "drafts_unwanted": fp,
        "clusters_missed": fn,
        "draft_precision": None if tp + fp == 0 else round(tp / (tp + fp), 4),
        "cluster_recall": None if tp + fn == 0 else round(tp / (tp + fn), 4),
    }


def commit() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seeds", type=int, default=200)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)
    now = datetime(2026, 12, 15, 12, tzinfo=UTC)  # fixed, so the file is reproducible
    rows = [evaluate(args.seeds, m, w, now) for m, w in SETTINGS]
    report = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "commit": commit(),
        "synthetic": True,
        "label": "SIMULATED, not field data",
        "scenarios": sorted(simulation.SCENARIOS),
        "seeds_per_scenario": args.seeds,
        "default": {
            "min_cases": outbreak_rules.MIN_CASES,
            "window_days": outbreak_rules.WINDOW.days,
        },
        "results": rows,
        "note": (
            "Designed clusters = scenario groups with >= 3 reports. At the default rule the check "
            "is partly circular (the scenarios were written around it). Other rows show how the "
            "team-chosen threshold and window change drafts on the same simulated reports."
        ),
    }
    out = (
        args.out or ROOT / "runs" / "eval" / f"outbreak-rule-sim-{datetime.now(UTC):%Y-%m-%d}.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    sys.stdout.write(f"validate_outbreak_rule: wrote {out}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
