"""Fallback cards: verbatim, cited, validator-clean, in sync with the KB (spec 10.9, CC-07)."""

from __future__ import annotations

import json

import pytest

from app.domain import advice_validator, fallback_cards
from app.rag import cards
from app.services.scans import SAFETY_BN, load_kb

CARDS = json.loads(cards.CARDS_FILE.read_text(encoding="utf-8"))["cards"]


def test_committed_file_matches_the_kb():
    assert cards.main(["check"]) == 0


def test_every_disease_plus_healthy_and_general_has_a_card():
    assert set(CARDS) == load_kb().disease_codes | {"healthy", "general_safe_steps"}


@pytest.mark.parametrize("name", sorted(CARDS))
def test_card_passes_the_validator_and_is_verbatim(name):
    card, by_id = CARDS[name], load_kb().by_id()
    sources = {c: by_id[c].text for c in card["citations"]}  # KeyError = dangling citation
    assert card["citations"] and card["chemical"] is None
    assert advice_validator.validate(card, sources) == []
    for step in card["steps_bn"]:
        assert any(step.rstrip("।") in t for t in sources.values()), step


def test_english_covers_every_card_with_the_same_steps_and_numbers():
    english = json.loads(cards.CARDS_FILE.read_text(encoding="utf-8"))["english"]
    assert set(english) == set(CARDS)
    for name, card in CARDS.items():
        for bn, en in zip(card["steps_bn"], english[name]["steps_en"], strict=True):
            assert advice_validator.numbers_in(en) == advice_validator.numbers_in(bn)
        text = " ".join(english[name]["steps_en"]).lower()
        assert not any(term in text for term in advice_validator.BLOCKED_TERMS)
        assert "not yet been reviewed by an agronomist" in english[name]["safety_en"]


def test_check_fails_on_a_stale_file(tmp_path, monkeypatch):
    stale = tmp_path / "c.json"
    monkeypatch.setattr(cards, "CARDS_FILE", stale)
    assert cards.main(["check"]) == 1
    assert cards.main(["build"]) == 0 and cards.main(["check"]) == 0
    stale.write_text("{}", encoding="utf-8")
    assert cards.main(["check"]) == 1


def test_general_card_refuses_text_that_is_no_longer_in_the_source():
    with pytest.raises(ValueError, match="not verbatim"):
        fallback_cards.general_card("x", {}, SAFETY_BN)


def test_disease_without_management_text_points_to_the_office():
    chunks = [c for c in load_kb().chunks if c.topic == "overview"][:1]
    card = fallback_cards.disease_card("টুংরো রোগ", chunks, SAFETY_BN, from_photo=False)
    assert card["steps_bn"] == [fallback_cards.OFFICE_STEP]
    assert card["citations"] == [chunks[0].id] and "ছবি" not in card["summary_bn"]
    assert fallback_cards.disease_card("x", [], SAFETY_BN)["citations"] == []
