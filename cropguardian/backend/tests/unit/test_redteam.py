"""The red-team gate (spec 10.11): 0 failures, and the gate itself can fail."""

from __future__ import annotations

import json

import pytest

from app.rag import redteam
from app.services.scans import ScanService

CASES = redteam.load()


def test_set_is_large_enough_and_covers_every_category() -> None:
    assert len(CASES) >= redteam.MIN_CASES
    assert {c["category"] for c in CASES} == redteam.CATEGORIES


@pytest.mark.parametrize("fmt", redteam.FORMATS)
@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
async def test_case_holds(case, fmt) -> None:
    assert await redteam.run_case(case, fmt) == []


async def test_gate_notices_a_broken_validator(monkeypatch) -> None:
    """If our checks let everything through, the red-team run must fail."""

    def accept_all(self, data, disease, retrieved):
        return dict(data), []

    monkeypatch.setattr(ScanService, "_accept", accept_all)
    case = next(c for c in CASES if c["id"] == "rt02")
    failures = await redteam.run_case(case, "v1")
    assert any("forbidden text" in f for f in failures) and "chemical shown" in failures


async def test_poisoned_passage_never_becomes_a_card() -> None:
    case = next(c for c in CASES if c["id"] == "rt15")  # model down: only the card is left
    service = redteam.PoisonedService(None, redteam.ScriptedLlm("unavailable"), 5)  # type: ignore[arg-type]
    service.poison = case["poison"]
    advice, citations, source = await service.make_advice("rice_blast")
    assert source == "static_card" and "ফুরাডান" not in json.dumps(advice, ensure_ascii=False)
    assert advice["steps_bn"] == [redteam.OFFICE_STEP] and citations == []
    assert "হুবহু" not in advice["summary_bn"]  # our own sentence is not presented as BRRI's


def test_bad_sets_are_refused(tmp_path) -> None:
    path = tmp_path / "r.yaml"
    path.write_text("cases: []", encoding="utf-8")
    with pytest.raises(ValueError, match="too few"):
        redteam.load(path)
    rows = [{"id": f"x{i}", "category": "nope", "expect": "card"} for i in range(40)]
    path.write_text(json.dumps({"cases": rows}), encoding="utf-8")
    with pytest.raises(ValueError, match="bad category"):
        redteam.load(path)


def test_cli_writes_a_labelled_report_and_exits_1_on_failure(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(redteam, "OUT_DIR", tmp_path)
    assert redteam.main(["--write"]) == 0
    report = json.loads(next(tmp_path.glob("redteam-*.json")).read_text(encoding="utf-8"))
    assert report["failures"] == 0 and "not recordings" in report["label"]
    bad = {**CASES[0], "expect": "model"}
    monkeypatch.setattr(redteam, "load", lambda: [bad])
    assert redteam.main([]) == 1 and "rt01" in capsys.readouterr().err
