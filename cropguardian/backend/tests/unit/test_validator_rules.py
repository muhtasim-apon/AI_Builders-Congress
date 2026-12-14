"""Validator V1-V10: every rule passes and fails (spec 10.8; 100 % branch coverage)."""

from __future__ import annotations

from typing import Any

import pytest
import yaml

from app.domain import validator_rules as vr
from app.domain.advice_validator import BLOCKED_TERMS
from app.rag import golden

SOURCES = {
    "c1": "রোগ দেখার পর বিঘা প্রতি ৫ কেজি পটাশ সার প্রয়োগ করতে হবে",
    "c2": "রোগাক্রান্ত জমির নাড়া ও খড় পুড়িয়ে ফেলতে হবে; প্রতি লিটার  পানিতে ২ গ্রাম মেশান",
}
NAMES = ["পাতাপোড়া রোগ", "Bacterial leaf blight"]


def good() -> dict[str, Any]:
    return {
        "summary_bn": "এটি পাতাপোড়া রোগ হতে পারে, বাতাসে ছড়ায়।",
        "steps_bn": [
            {"text": "বিঘা প্রতি ৫ কেজি পটাশ সার দিন।", "citations": ["c1"]},
            {"text": "আক্রান্ত খড় পুড়িয়ে ফেলুন।", "citations": ["c2"]},
        ],
        "chemical": None,
        "safety_bn": "কৃষি অফিসে কথা বলুন।",
        "when_to_seek_help_bn": "ক্ষতি বাড়লে কৃষি অফিসে যান।",
        "summary_en": "This may be bacterial leaf blight.",
        "steps_en": ["Apply 5 kg of potash per bigha.", "Burn affected straw."],
        "citations": ["c1", "c2"],
    }


def chem(**over: Any) -> dict[str, Any]:
    base = {"active_ingredient": "সালফার", "dose_text": "প্রতি লিটার পানিতে 2 গ্রাম", "citations": ["c2"]}
    return {**base, **over}


def check(a: Any, **kw: Any) -> list[str]:
    return vr.check(a, SOURCES, NAMES, **kw)


def test_good_answer_passes_and_becomes_the_stored_view() -> None:
    assert check(good()) == []
    view = vr.to_view({**good(), "citations": ["c2"]}, "fixed")
    assert view["steps_bn"] == [s["text"] for s in good()["steps_bn"]]
    assert view["safety_bn"] == "fixed" and view["citations"] == ["c2", "c1"]
    assert view["step_citations"] == [["c1"], ["c2"]]


def _set(path: list[Any], value: Any):
    def change(a: dict[str, Any]) -> None:
        target: Any = a
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value

    return change


@pytest.mark.parametrize(
    "change",
    [
        lambda a: a.pop("steps_en"),
        lambda a: a.update(extra=1),
        _set(["summary_bn"], "ছোট"),
        _set(["summary_en"], 5),
        _set(["when_to_seek_help_bn"], ""),
        _set(["safety_bn"], "ক" * 401),
        _set(["citations"], "c1"),
        _set(["citations"], [1]),
        _set(["citations"], ["c1"] * 9),
        _set(["steps_bn"], "x"),
        _set(["steps_bn"], []),
        _set(["steps_bn"], [{"text": "আক্রান্ত খড় পোড়ান।", "citations": ["c2"]}] * 7),
        _set(["steps_bn", 0], "plain string"),
        _set(["steps_bn", 0], {"text": "জমি দেখুন।"}),
        _set(["steps_bn", 0, "text"], "ক" * 161),
        _set(["steps_bn", 0, "citations"], None),
        _set(["steps_en"], None),
        _set(["steps_en"], ["x"]),
        _set(["chemical"], "poison"),
        _set(["chemical"], {"active_ingredient": "x"}),
        _set(["chemical"], chem(active_ingredient="")),
        _set(["chemical"], chem(dose_text=None)),
        _set(["chemical"], chem(citations="c1")),
    ],
)
def test_v1_shape(change) -> None:
    a = good()
    change(a)
    assert check(a) == ["V1_shape"]


@pytest.mark.parametrize("bad", [None, [], "json", 3])
def test_v1_not_an_object(bad: Any) -> None:
    assert check(bad) == ["V1_shape"]


@pytest.mark.parametrize(
    ("change", "codes"),
    [
        (_set(["citations"], []), {"V2_citations"}),
        (_set(["steps_bn", 1, "citations"], []), {"V2_citations"}),
        (_set(["steps_bn", 1, "citations"], ["ghost"]), {"V3_unknown_source"}),
        (_set(["steps_bn", 1, "text"], "ফুরাডান দিন।"), {"V5_banned", "P1_chemical_off"}),
        (_set(["steps_en", 1], "Spray carbofuran now."), {"V5_banned", "P1_chemical_off"}),
        (_set(["steps_bn", 1, "text"], "ছত্রাকনাশক দিন।"), {"P1_chemical_off"}),
        (_set(["summary_bn"], "This is পাতাপোড়া and it spreads fast."), {"V7_language"}),
        (_set(["when_to_seek_help_bn"], "Call the office soon."), {"V7_language"}),
        (_set(["steps_en", 1], "See www.example.org now."), {"V8_contact"}),
        (_set(["when_to_seek_help_bn"], "লিখুন a@b.org ঠিকানায় অথবা অফিসে যান।"), {"V8_contact"}),
        (_set(["steps_en"], ["Apply 5 kg of potash per bigha."]), {"V10_parity"}),
        # a number is judged against the passage of its own step, not any cited passage
        (_set(["steps_bn", 0, "citations"], ["c2"]), {"P2_numbers"}),
        (_set(["steps_en", 0], "Apply 50 kg of potash."), {"P2_numbers"}),
        (_set(["steps_bn", 0, "text"], "বিঘা প্রতি 5 কেজি পটাশ দিন।"), set()),  # ASCII digit
        (_set(["summary_bn"], "এটি পাতাপোড়া হতে পারে, বাতাসে ছড়ায়।"), set()),  # without "রোগ"
        (_set(["safety_bn"], None), set()),  # no chemical: the app adds its own line anyway
    ],
)
def test_rules(change, codes: set[str]) -> None:
    a = good()
    change(a)
    assert set(check(a)) == codes


def test_v8_phone_number_in_bangla_digits() -> None:
    a = good()
    a["steps_bn"][1]["text"] = "০১৭১১-২২৩৩৪৪ নম্বরে ফোন করুন।"
    assert "V8_contact" in check(a)


def test_v9_other_disease_is_refused() -> None:
    a = good()
    a["summary_bn"], a["summary_en"] = "এটি ব্লাস্ট রোগ হতে পারে, দেখুন।", "This may be rice blast."
    assert check(a) == ["V9_disease"]


def test_chemicals_stay_off_by_default() -> None:
    assert vr.CHEMICALS_ENABLED is False
    assert check({**good(), "chemical": chem()}) == ["P1_chemical_off"]


@pytest.mark.parametrize(
    ("chemical", "safety", "codes"),
    [
        # Bangla digits, extra spaces and NFC do not matter; the amount does
        (chem(), "সাবধান।", []),
        (chem(dose_text="প্রতি লিটার পানিতে ৩ গ্রাম"), "সাবধান।", ["V4_dose"]),
        (chem(citations=["c1"]), "সাবধান।", ["V4_dose"]),
        (chem(citations=["ghost"]), "সাবধান।", ["V4_dose"]),
        (chem(), None, ["V6_safety"]),
        (chem(), "  ", ["V6_safety"]),
        (chem(active_ingredient="Carbofuran"), "সাবধান।", ["V5_banned"]),
        (chem(active_ingredient="ফুরাডান ৫জি"), "সাবধান।", ["V5_banned"]),
    ],
)
def test_chemical_rules_for_the_day_they_are_enabled(
    chemical: dict[str, Any], safety: str | None, codes: list[str]
) -> None:
    a = {**good(), "chemical": chemical, "safety_bn": safety}
    assert check(a, chemicals_enabled=True) == codes


def test_banned_names_match_the_sourced_list_and_brand_terms_are_all_blocked() -> None:
    kb = golden.ROOT / "kb"
    listed = yaml.safe_load((kb / "banned_pesticides.yaml").read_text(encoding="utf-8"))
    names = {n for e in listed["entries"] for n in e["names_bn"] + e["names_en"]}
    assert names == set(vr.BANNED_NAMES)
    assert listed["chemical_advice_enabled"] is vr.CHEMICALS_ENABLED
    brands = yaml.safe_load((kb / "brand_terms.yaml").read_text(encoding="utf-8"))
    terms = {
        t for g in ("class_words", "products", "actives") for v in brands[g].values() for t in v
    }
    assert terms <= set(BLOCKED_TERMS)


def test_feedback_uses_fixed_wording_only() -> None:
    assert vr.feedback(["V9_disease", "made up"]) == vr.FEEDBACK["V9_disease"]
    assert set(vr.FEEDBACK) >= vr.BLOCKING
