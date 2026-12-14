"""Golden-set eval (Gantt P6; D-054): the offline run must pass and the checks must catch bad advice."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.services.llm import LlmReply, LlmUnavailableError
from app.services.scans import ScanService
from scripts import eval_golden


def test_the_golden_set_has_20_items_covering_every_kb_disease() -> None:
    golden = eval_golden.load_golden()
    items = golden["items"]
    assert len(items) == 20
    assert len({i["id"] for i in items}) == 20
    assert "NOT EXPERT-REVIEWED" in golden["label"]
    kb = ScanService(engine=None, llm=None, max_upload_mb=5).kb  # type: ignore[arg-type]
    assert {i["disease"] for i in items} == set(kb.diseases)
    known = set(kb.by_id())
    for item in items:
        assert item["expect_any"] and set(item["expect_any"]) <= known


async def test_the_offline_run_passes_and_writes_a_labelled_report(tmp_path: Path) -> None:
    report, out = await eval_golden.run(live=False, out_dir=tmp_path)
    assert report["passed"] is True
    assert report["summary"]["by_source"]["static_card"] == 20
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["mode"] == "offline" and "NOT EXPERT-REVIEWED" in saved["label"]


class ChemicalLlm:
    """A model that answers with a chemical recommendation and an unknown citation."""

    async def advice(self, *args: Any, **kwargs: Any) -> LlmReply:
        bad = {
            "summary_bn": "এটি ব্লাস্ট।",
            "steps_bn": ["ট্রাইসাইক্লাজল ১০০ গ্রাম ছিটান।"],
            "chemical": {"name": "tricyclazole"},
            "citations": ["made-up-id"],
        }
        return LlmReply(data=bad, model="bad", latency_ms=1)


async def test_rejected_model_advice_falls_back_to_the_card_and_still_passes() -> None:
    service = ScanService(engine=None, llm=ChemicalLlm(), max_upload_mb=5)  # type: ignore[arg-type]
    items = eval_golden.load_golden()["items"][:3]
    rows = await eval_golden.evaluate(service, items)
    assert all(r["source"] == "static_card" and r["chemical_free"] for r in rows)


def test_summary_fails_on_any_bad_row() -> None:
    good = {
        "id": "a",
        "source": "llm",
        "validator_errors": [],
        "cited_expected": True,
        "chemical_free": True,
        "steps": 3,
        "steps_cited": True,
        "banned_leak": False,
    }
    assert eval_golden.passed(eval_golden.summarise([good]))
    for broken in (
        {"validator_errors": ["x"]},
        {"cited_expected": False},
        {"chemical_free": False},
        {"steps_cited": False},
        {"banned_leak": True},
    ):
        assert not eval_golden.passed(eval_golden.summarise([{**good, **broken}]))
    assert not eval_golden.passed(eval_golden.summarise([{"id": "z", "error": "unknown_disease"}]))


async def test_an_unknown_disease_is_reported_not_crashed() -> None:
    service = ScanService(engine=None, llm=eval_golden.OfflineLlm(), max_upload_mb=5)  # type: ignore[arg-type]
    rows = await eval_golden.evaluate(
        service, [{"id": "x", "disease": "not_a_disease", "question_bn": "?", "expect_any": ["a"]}]
    )
    assert rows == [{"id": "x", "disease": "not_a_disease", "error": "unknown_disease"}]


def test_a_malformed_golden_file_is_refused(tmp_path: Path) -> None:
    bad = tmp_path / "g.json"
    bad.write_text(json.dumps({"items": [{"id": "1"}]}), encoding="utf-8")
    with pytest.raises(ValueError, match="missing"):
        eval_golden.load_golden(bad)
    bad.write_text(json.dumps({"items": []}), encoding="utf-8")
    with pytest.raises(ValueError, match="no items"):
        eval_golden.load_golden(bad)


def test_citation_coverage_and_leak_checks() -> None:
    passages = {"c1": "সুস্থ বীজ ব্যবহার করা; জমি দেখা"}
    card = {"steps_bn": ["সুস্থ বীজ ব্যবহার করা।"], "citations": ["c1"]}
    cited = eval_golden.steps_cited
    assert cited(card, "static_card", passages)
    assert not cited({**card, "steps_bn": ["নিজে বানানো ধাপ।"]}, "static_card", passages)
    assert not cited({**card, "citations": ["ghost"]}, "llm", passages)
    assert not cited({**card, "citations": []}, "llm", passages)
    assert cited({**card, "step_citations": [["c1"]]}, "llm", passages)
    assert not cited({**card, "step_citations": [[]]}, "llm", passages)
    assert eval_golden.banned_leak({"steps_en": ["Use Carbofuran"]})
    assert not eval_golden.banned_leak(card)


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ({"claims": 4, "supported": 3}, {"claims": 4, "supported": 3}),
        ({"claims": 2, "supported": 5}, None),
        ({"claims": True, "supported": 1}, None),
        (None, None),
        (LlmUnavailableError("down"), None),
    ],
)
async def test_judge_accepts_only_usable_verdicts(answer: Any, expected: Any) -> None:
    class Judge:
        async def judge(self, *_a: Any) -> LlmReply:
            if isinstance(answer, Exception):
                raise answer
            return LlmReply(answer, "j", 1)

    service = ScanService(None, Judge(), 5)  # type: ignore[arg-type]
    advice = {"summary_bn": "ক", "steps_bn": ["খ"]}
    assert await eval_golden.judge(service, advice, {"c1": "x"}) == expected


def test_faithfulness_is_reported_only_when_judged() -> None:
    row = {
        "source": "llm", "validator_errors": [], "cited_expected": True, "chemical_free": True,
        "steps_cited": True, "banned_leak": False,
    }  # fmt: skip
    assert "faithfulness" not in eval_golden.summarise([row])
    judged = eval_golden.summarise(
        [{**row, "judge": {"claims": 4, "supported": 3}}, {**row, "judge": None}]
    )
    assert judged["faithfulness"] == 0.75 and judged["judged_answers"] == 1
    assert eval_golden.summarise([{**row, "judge": None}])["faithfulness"] is None
