"""Handoff T1 script, without the network: selection, the app path, stopping, scoring."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from app.services.llm import LlmReply, LlmUnavailableError
from scripts import hosted_vision_eval as h

ROOT = Path(__file__).resolve().parents[3]
SPLIT = ROOT / "ml" / "configs" / "split_v1.csv"
CODES = frozenset({"rice_blast", "brown_spot", "tungro"})


def leaf(tmp_path: Path, name: str = "leaf.jpg") -> Path:
    from PIL import Image

    img = Image.effect_noise((320, 320), 60).convert("RGB")  # textured, so not "poor image"
    path = tmp_path / name
    img.save(path, "JPEG")
    return path


def test_select_takes_only_test_rows_up_to_the_limit() -> None:
    rows = h.select(SPLIT, 2)
    assert rows and all(n <= 2 for n in _per_label(rows).values())
    assert set(_per_label(rows)) <= set(h.EXPECTED)
    with pytest.raises(ValueError):
        h.select(SPLIT, 0)


def _per_label(rows: list[tuple[str, str, str]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for _d, _p, lab in rows:
        out[lab] = out.get(lab, 0) + 1
    return out


def test_run_uses_the_app_decision_and_stops_at_the_daily_cap(tmp_path: Path) -> None:
    replies: list[Any] = [
        {"crop": "rice", "image_quality": "good", "disease": "rice_blast", "confidence": 0.9},
        {"crop": "rice", "image_quality": "good", "disease": "rice_blast", "confidence": 0.3},  # abstains
        LlmUnavailableError("http_500"),  # one failure is a model_error, not a stop
        LlmUnavailableError("daily_cap"),  # the budget guard ends the run
        {"crop": "rice", "image_quality": "good", "disease": "tungro", "confidence": 0.9},
    ]

    async def vision(_jpeg: bytes) -> LlmReply:
        nxt = replies.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return LlmReply(data=nxt, model="fake", latency_ms=1)

    path = leaf(tmp_path)
    bad = tmp_path / "not-an-image.jpg"
    bad.write_bytes(b"hello")
    items = [("blast", path), ("blast", path), ("blast", path), ("blast", bad), ("tungro", path),
             ("tungro", path)]  # fmt: skip
    rows, stopped = asyncio.run(h.run(items, vision, CODES, 5 * 1024 * 1024))
    assert stopped == "daily_cap"
    assert [r["answer"] for r in rows] == ["rice_blast", "not_sure", "not_sure", "not_sure"]
    assert rows[2]["reason"] == "model_error" and rows[3]["reason"] == "unsupported_image_type"


def test_score_counts_honest_abstention_as_correct_where_the_app_cannot_know() -> None:
    rows = [
        {"label": "blast", "answer": "rice_blast", "band": "high", "reason": None},
        {"label": "blast", "answer": "brown_spot", "band": "high", "reason": None},
        {"label": "narrow_brown_spot", "answer": "not_sure", "band": None, "reason": "x"},
        {"label": "ood", "answer": "rice_blast", "band": "high", "reason": None},  # a drawing
    ]
    got = h.score(rows)
    assert got["n"] == 4 and got["accuracy"] == 0.5
    assert got["recall_per_label"] == {"blast": 0.5, "narrow_brown_spot": 1.0, "ood": 0.0}
    assert got["abstain_rate"] == 0.25
    assert got["accuracy_when_answered"] == round(1 / 3, 4)
    assert got["by_band"] == {"high": {"n": 3, "correct": 1}}
    assert got["confusion"]["ood"] == {"rice_blast": 1}
    with pytest.raises(ValueError):
        h.score([])
