"""The golden set file and the eval runner (spec 10.11). No metric threshold is asserted here."""

from __future__ import annotations

import asyncio
import json
from collections import Counter

import pytest
import yaml

from app.rag import golden
from app.services.scans import load_kb


def write(tmp_path, **over):
    item = {"id": "x1", "disease": "tungro", "type": "cause", "style": "bn", "question": "কেন?",
            "relevant": ["c1"]}  # fmt: skip
    data = {"version": "t", "label": golden.LABEL, "items": [{**item, **over}]}
    path = tmp_path / "g.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return path


def test_golden_set_is_labelled_complete_and_points_at_the_right_disease():
    kb = load_kb()
    data = golden.load_golden(chunk_ids=kb.by_id())
    assert len(data["items"]) >= 60
    assert set(Counter(i["disease"] for i in data["items"])) == set(kb.disease_codes)
    for item in data["items"]:
        assert {kb.by_id()[c].disease for c in item["relevant"]} == {item["disease"]}, item["id"]


def test_golden_set_keeps_the_generation_items_in_sync():
    path = golden.ROOT / "backend" / "app" / "data" / "golden_qa.json"
    old = json.loads(path.read_text(encoding="utf-8"))["items"]
    new = {i["id"]: i for i in golden.load_golden()["items"]}
    for item in old:
        got = new[item["id"]]
        assert (got["disease"], got["question"], got["relevant"]) == (
            item["disease"], item["question_bn"], item["expect_any"],
        )  # fmt: skip


@pytest.mark.parametrize(
    "over",
    [{"relevant": []}, {"question": " "}, {"type": "dose"}, {"style": "fr"}, {"id": ""},
     {"relevant": ["nope"]}],
)  # fmt: skip
def test_bad_items_are_refused(tmp_path, over):
    with pytest.raises(ValueError):
        golden.load_golden(write(tmp_path, **over), chunk_ids=["c1"])


def test_unlabelled_or_empty_set_is_refused(tmp_path):
    path = tmp_path / "g.yaml"
    for body in ("items: []", f"label: {golden.LABEL}\nitems: []", "[]"):
        path.write_text(body, encoding="utf-8")
        with pytest.raises(ValueError):
            golden.load_golden(path)


def test_score_reports_misses():
    items = [
        {"id": "a", "style": "bn", "type": "cause", "relevant": ["c1"]},
        {"id": "b", "style": "en", "type": "cause", "relevant": ["c2", "c9"]},
    ]

    async def rank(_item, _known):
        return ["c1", "c2"]

    got = asyncio.run(golden.score(items, rank, known=True))
    assert got["recall_at_8"] == 0.75 and got["mrr_at_8"] == 0.75
    assert got["incomplete_at_8"] == ["b"] and got["by_style"]["en"]["n"] == 1


def test_offline_eval_runs_without_a_database(capsys):
    assert golden.main(["eval"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["label"] == golden.LABEL and set(report["results"]) == {"legacy"}
