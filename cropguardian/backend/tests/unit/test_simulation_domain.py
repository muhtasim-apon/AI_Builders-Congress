"""Simulation S1-S4 (pure; D-055): deterministic, inside the window, refuses bad input."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.domain import outbreak_rules, simulation

NOW = datetime(2026, 12, 14, 6, 0, tzinfo=UTC)


@pytest.mark.parametrize("code", sorted(simulation.SCENARIOS))
def test_same_seed_same_reports_and_all_inside_the_window(code: str) -> None:
    first = simulation.generate(code, 42, NOW)
    assert first == simulation.generate(code, 42, NOW)
    assert all(NOW - outbreak_rules.WINDOW < r.at < NOW for r in first)
    assert [r.at for r in first] == sorted(r.at for r in first)


@pytest.mark.parametrize("code", sorted(simulation.SCENARIOS))
def test_the_outbreak_rule_finds_exactly_the_expected_clusters(code: str) -> None:
    reports = simulation.generate(code, 3, NOW)
    cases = [outbreak_rules.Case(r.disease, r.region_code, r.at) for r in reports if r.disease]
    found = outbreak_rules.clusters(cases, NOW)
    assert len(found) == simulation.SCENARIOS[code].expected_drafts


def test_different_seeds_move_the_times() -> None:
    a = simulation.generate("S1", 1, NOW)
    b = simulation.generate("S1", 2, NOW)
    assert [r.at for r in a] != [r.at for r in b]
    assert sorted((r.disease or "", r.region_code) for r in a) == sorted(
        (r.disease or "", r.region_code) for r in b
    )


def test_run_ids_match_the_database_check() -> None:
    assert simulation.run_id("S1", 42) == "S1-0000002a"
    assert simulation.run_id("S4", 2**32 - 1) == "S4-ffffffff"


@pytest.mark.parametrize(
    ("scenario", "seed", "now"),
    [
        ("S9", 1, NOW),
        ("S1", -1, NOW),
        ("S1", 2**32, NOW),
        ("S1", 1, datetime(2026, 12, 14)),  # naive time
    ],
)
def test_bad_input_is_refused(scenario: str, seed: int, now: datetime) -> None:
    with pytest.raises(ValueError):
        if now.tzinfo is None:
            simulation.generate(scenario, seed, now)
        else:
            simulation.run_id(scenario, seed)


def test_scenarios_only_use_known_divisions() -> None:
    for s in simulation.SCENARIOS.values():
        assert all(region in outbreak_rules.DIVISIONS for _d, region, _n in s.groups)
    assert simulation.SCENARIOS["S2"].expected_drafts == 0
    assert simulation.SCENARIOS["S4"].expected_drafts == 0
    assert timedelta(0) < outbreak_rules.WINDOW
