"""Demo outbreak simulation, scenarios S1-S4 (Gantt P8 "simulation core + scenarios"; D-055).
Pure logic: no DB, no clock, no global random state (the caller passes `now` and the seed).

Every generated report is SIMULATED demo data: the service stores it only in the demo tenant with
`synthetic = true` and the run id, and the screens label it. The same (scenario, seed, now) always
gives the same reports, so a demo and its test are repeatable.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.domain.outbreak_rules import DIVISIONS, MIN_CASES, WINDOW


@dataclass(frozen=True)
class SimReport:
    disease: str | None  # None = healthy leaf
    region_code: str
    at: datetime


@dataclass(frozen=True)
class Scenario:
    code: str
    title_en: str
    title_bn: str
    # (disease or None, division, how many) per group
    groups: tuple[tuple[str | None, str, int], ...]

    @property
    def expected_drafts(self) -> int:
        return sum(1 for d, _r, n in self.groups if d is not None and n >= MIN_CASES)


SCENARIOS: dict[str, Scenario] = {
    "S1": Scenario(
        "S1",
        "Brown spot cluster in Dhaka division",
        "ঢাকা বিভাগে বাদামি দাগ রোগের গুচ্ছ",
        (("brown_spot", "BD-C", 5), (None, "BD-C", 3)),
    ),
    "S2": Scenario(
        "S2",
        "Scattered blast reports below the threshold",
        "সীমার নিচে ছড়ানো ব্লাস্ট রোগের খবর",
        (("rice_blast", "BD-E", MIN_CASES - 1), ("rice_blast", "BD-F", 1), (None, "BD-E", 4)),
    ),
    "S3": Scenario(
        "S3",
        "Two clusters in two divisions",
        "দুই বিভাগে দুটি গুচ্ছ",
        (("rice_blast", "BD-G", 4), ("bacterial_leaf_blight", "BD-A", 3), (None, "BD-H", 2)),
    ),
    "S4": Scenario(
        "S4",
        "Healthy leaves everywhere (no alert expected)",
        "সব জায়গায় সুস্থ পাতা (কোনো সতর্কতা নয়)",
        tuple((None, code, 2) for code in DIVISIONS),
    ),
}


def run_id(scenario: str, seed: int) -> str:
    """`S1-0000002a`: the scenario plus the seed as 8 hex digits (matches the DB check)."""
    if scenario not in SCENARIOS:
        raise ValueError("unknown scenario")
    if not 0 <= seed < 2**32:
        raise ValueError("seed out of range")
    return f"{scenario}-{seed:08x}"


def generate(scenario: str, seed: int, now: datetime) -> list[SimReport]:
    """Reports spread over the outbreak window (never in the future, never older than it), in
    time order. Deterministic for (scenario, seed, now)."""
    if scenario not in SCENARIOS:
        raise ValueError("unknown scenario")
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    rng = random.Random(seed)  # noqa: S311 (demo data, not security)
    span = int((WINDOW - timedelta(hours=1)).total_seconds())
    reports = [
        SimReport(disease, region, now - timedelta(seconds=rng.randint(60, span)))
        for disease, region, count in SCENARIOS[scenario].groups
        for _ in range(count)
    ]
    reports.sort(key=lambda r: (r.at, r.region_code, r.disease or ""))
    return reports
