"""kb/banned_pesticides.yaml: sourced, blocked by the validator, never a licence to advise."""

from __future__ import annotations

import copy

import pytest
import yaml

from app.domain import advice_validator, banned
from app.rag import golden, sources

KB = golden.ROOT / "kb"
DATA = yaml.safe_load((KB / "banned_pesticides.yaml").read_text(encoding="utf-8"))
IDS = {d["id"] for d in sources.load(KB / "sources.yaml")["documents"]}
NAMES = [n for e in DATA["entries"] for n in e["names_bn"] + e["names_en"]]


def check(data):
    return banned.problems(data, IDS, advice_validator.BLOCKED_TERMS)


def test_committed_list_is_valid_and_declares_itself_incomplete():
    assert check(DATA) == []
    assert DATA["complete"] is False and DATA["chemical_advice_enabled"] is False


@pytest.mark.parametrize(
    ("field", "value", "expect"),
    [
        ("id", "Bad Id", "bad or duplicate id"),
        ("status", "maybe", "status"),
        ("source_id", "wikipedia", "source_id"),
        ("order_no", " ", "order_no"),
        ("order_date", "2023", "order_date"),
        ("names_bn", [], "names are required"),
        ("names_en", ["carbofuran", "newpoison"], "does not block ['newpoison']"),
    ],
)
def test_bad_entries_are_reported(field, value, expect):
    data = copy.deepcopy(DATA)
    data["entries"][0][field] = value
    assert any(expect in p for p in check(data))


def test_bad_lists_are_reported():
    assert check([]) and check({"entries": "x"})
    twice = {**DATA, "entries": DATA["entries"] * 2}
    assert any("duplicate" in p for p in check(twice))
    assert "no entries" in check({**DATA, "entries": []})
    assert any("must stay false" in p for p in check({**DATA, "chemical_advice_enabled": True}))
    assert any("complete" in p for p in check({**DATA, "complete": "yes"}))


@pytest.mark.parametrize("name", NAMES)
def test_advice_naming_a_banned_ingredient_is_blocked(name):
    advice = {
        "summary_bn": "এটি ব্লাস্ট হতে পারে।",
        "steps_bn": [f"জমিতে {name} দিন।"],
        "chemical": None,
        "safety_bn": "কৃষি অফিসে কথা বলুন।",
        "citations": ["c1"],
    }
    assert "V4_chemical" in advice_validator.validate(advice, {"c1": "x"})
