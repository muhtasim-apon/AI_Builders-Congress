"""Outbreak rule v1 (Gantt P3, Apon step 5). Pure logic: no DB, no clock (now is passed in).

Diagnosed scans from N DIFFERENT reporters, same disease, same division, inside a rolling window
=> one DRAFT alert. One farmer photographing the same field three times is one report, not an
outbreak (DECISIONS D-067). A draft is only a suggestion: a reviewer must approve it before any
farmer sees it, and the farmer-facing text always says "possible outbreak, unverified".
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

MIN_CASES = 3
WINDOW = timedelta(days=7)
DIVISIONS = {
    "BD-A": ("বরিশাল", "Barishal"),
    "BD-B": ("চট্টগ্রাম", "Chattogram"),
    "BD-C": ("ঢাকা", "Dhaka"),
    "BD-D": ("খুলনা", "Khulna"),
    "BD-E": ("রাজশাহী", "Rajshahi"),
    "BD-F": ("রংপুর", "Rangpur"),
    "BD-G": ("সিলেট", "Sylhet"),
    "BD-H": ("ময়মনসিংহ", "Mymensingh"),
}


@dataclass(frozen=True)
class Case:
    disease: str
    region_code: str
    at: datetime
    reporter: str = ""  # who reported it; "" = an independent report (each counts once)


@dataclass(frozen=True)
class Cluster:
    disease: str
    region_code: str
    count: int  # photos in the window
    first: datetime
    last: datetime
    reporters: int = 0  # distinct reporters; the rule compares THIS with min_cases


def clusters(
    cases: Iterable[Case],
    now: datetime,
    *,
    min_cases: int = MIN_CASES,
    window: timedelta = WINDOW,
) -> list[Cluster]:
    """Group in-window cases by (disease, division); return groups with >= min_cases distinct
    reporters (a case with an empty reporter counts as its own reporter).

    Window edges: a case exactly `window` old is INCLUDED; a case in the future is ignored
    (clock skew must never manufacture an outbreak)."""
    if min_cases < 1:
        raise ValueError("min_cases must be >= 1")
    start = now - window
    groups: dict[tuple[str, str], list[datetime]] = {}
    who: dict[tuple[str, str], set[str]] = {}
    for index, case in enumerate(cases):
        if case.region_code not in DIVISIONS or not case.disease:
            continue
        if case.at < start or case.at > now:
            continue
        key = (case.disease, case.region_code)
        groups.setdefault(key, []).append(case.at)
        who.setdefault(key, set()).add(case.reporter or f"#{index}")
    out = [
        Cluster(
            disease=d,
            region_code=r,
            count=len(ts),
            first=min(ts),
            last=max(ts),
            reporters=len(who[(d, r)]),
        )  # fmt: skip
        for (d, r), ts in groups.items()
        if len(who[(d, r)]) >= min_cases
    ]
    out.sort(key=lambda c: (-c.count, c.disease, c.region_code))
    return out


ESCALATE_FACTOR = 2  # a new draft beside an approved alert only when the photos at least double


def needs_new_draft(
    count: int, approved_count: int | None, *, factor: int = ESCALATE_FACTOR
) -> bool:
    """Should a firing cluster become a draft? Not while an approved alert for the same disease
    and division still covers the window (`approved_count` = its photo count), unless the count
    has grown by `factor`. Without this, every new photo after an approval re-raised the same
    outbreak as another alert (handoff T2). An approved alert is never edited: changing what
    farmers read needs a reviewer again."""
    if count < 0 or (approved_count is not None and approved_count < 0):
        raise ValueError("counts must be >= 0")
    if factor < 2:
        raise ValueError("factor must be >= 2")
    if approved_count is None:
        return True
    return count >= factor * max(approved_count, 1)


# --- weather risk band (Gantt P8 "engine, weather"; DECISIONS D-055) ---------------------------
# Division head-quarter cities, used ONLY to ask for the division's weather (never a farm location).
DIVISION_POINTS: dict[str, tuple[float, float]] = {
    "BD-A": (22.70, 90.37),  # Barishal
    "BD-B": (22.36, 91.78),  # Chattogram
    "BD-C": (23.81, 90.41),  # Dhaka
    "BD-D": (22.85, 89.54),  # Khulna
    "BD-E": (24.37, 88.60),  # Rajshahi
    "BD-F": (25.74, 89.25),  # Rangpur
    "BD-G": (24.89, 91.87),  # Sylhet
    "BD-H": (24.75, 90.41),  # Mymensingh
}
RISK_RULE_LABEL = (
    "Rule of thumb, team-authored, not validated: the BRRI fact sheets name humid, wet weather "
    "and storms as favouring these diseases, so more humidity and rain mean a higher band."
)


@dataclass(frozen=True)
class Weather:
    """Forecast summary for a division (next days)."""

    humidity_mean: float  # %
    rain_mm: float  # total over the forecast days
    temp_min: float  # deg C
    temp_max: float  # deg C


@dataclass(frozen=True)
class Risk:
    band: str  # low | medium | high | unknown
    reasons: tuple[str, ...]


def risk_band(weather: Weather | None) -> Risk:
    """Weather-only band for a draft alert. `None` (weather unavailable) -> unknown, never blocks.

    Out-of-range numbers (a broken feed) count as unavailable rather than producing a band."""
    if weather is None:
        return Risk("unknown", ("weather_unavailable",))
    w = weather
    if not (0 <= w.humidity_mean <= 100 and 0 <= w.rain_mm <= 2000) or not (
        -10 <= w.temp_min <= w.temp_max <= 55
    ):
        return Risk("unknown", ("weather_invalid",))
    score = 0
    reasons: list[str] = []
    if w.humidity_mean >= 85:
        score += 2
        reasons.append("humidity_very_high")
    elif w.humidity_mean >= 70:
        score += 1
        reasons.append("humidity_high")
    if w.rain_mm >= 20:
        score += 2
        reasons.append("heavy_rain")
    elif w.rain_mm >= 5:
        score += 1
        reasons.append("rain")
    band = "high" if score >= 3 else "medium" if score == 2 else "low"
    return Risk(band, tuple(reasons) or ("dry",))
