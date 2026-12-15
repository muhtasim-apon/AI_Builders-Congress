"""Handoff T5 script: the outbreak rule vs the simulation scenarios (simulated, not field data)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from scripts import validate_outbreak_rule as v

NOW = datetime(2026, 12, 15, 12, tzinfo=UTC)


def test_default_rule_raises_exactly_the_designed_drafts() -> None:
    got = v.evaluate(20, 3, 7, NOW)
    assert (got["drafts_unwanted"], got["clusters_missed"]) == (0, 0)
    assert got["drafts_correct"] == 20 * 3  # S1: 1 cluster, S3: 2, S2/S4: none


def test_other_thresholds_show_the_trade_off() -> None:
    assert v.evaluate(20, 2, 7, NOW)["drafts_unwanted"] > 0  # S2's two blast reports fire
    assert v.evaluate(20, 4, 7, NOW)["clusters_missed"] > 0  # S3's three-report cluster is lost


def test_bad_input_is_refused_and_the_file_is_labelled(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        v.evaluate(0, 3, 7, NOW)
    out = tmp_path / "r.json"
    assert v.main(["--seeds", "2", "--out", str(out)]) == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["synthetic"] is True and data["label"].startswith("SIMULATED")
    assert len(data["results"]) == len(v.SETTINGS)
