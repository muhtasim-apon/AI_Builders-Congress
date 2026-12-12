"""Unit tests for the pure voice-agent policy (plan.md P3). Target: 100% branch coverage."""

from __future__ import annotations

import copy
import json
import re
import unicodedata
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.domain import voice_policy as vp

DATA = Path(__file__).resolve().parents[2] / "app" / "data"
KNOWN = frozenset(json.loads((DATA / "kb_brri_rice.json").read_text(encoding="utf-8"))["diseases"])
RAW_BANK = json.loads((DATA / "clarify_questions.json").read_text(encoding="utf-8"))
BANK = vp.parse_bank(RAW_BANK, KNOWN)


def state(**kw):
    base = {"transcript": "", "intent": "describe_problem", "candidates": [], "known": KNOWN}
    base.update(kw)
    return vp.make_state(**base)


def decide(**kw):
    return vp.next_action(state(**kw), BANK)


# --- question bank ----------------------------------------------------------------------------------
def test_real_bank_is_valid_and_covers_every_kb_disease():
    covered = set().union(*(q.covers for q in BANK.values()))
    assert covered == set(KNOWN)
    for q in BANK.values():
        assert q.option("dont_know") is not None and q.option("dont_know").disease is None
        assert q.option("nope") is None


def broken(mutate):
    raw = copy.deepcopy(RAW_BANK)
    mutate(raw)
    return raw


@pytest.mark.parametrize(
    "raw",
    [
        None,
        {"questions": "not a list"},
        broken(lambda r: r["questions"][0].update(id="Bad Id")),
        broken(lambda r: r["questions"][0].update(options="x")),
        broken(lambda r: r["questions"][0].update(options=r["questions"][0]["options"][:1])),
        broken(lambda r: r["questions"][0]["options"].extend([{}, {}])),
        broken(lambda r: r["questions"][0]["options"].__setitem__(0, "not a dict")),
        broken(lambda r: r["questions"][0]["options"][0].update(id="../x")),
        broken(lambda r: r["questions"][0]["options"][0].update(disease="covid")),
        broken(lambda r: r["questions"][0]["options"][0].update(text={"bn": "only bn"})),
        broken(lambda r: r["questions"][0]["options"][0].update(text={"bn": "english", "en": "x"})),
        broken(lambda r: r["questions"][0]["options"][0].update(text={"bn": "দাগ", "en": "  "})),
        broken(lambda r: r["questions"][0].update(text=None)),
        broken(lambda r: r["questions"][0]["options"][1].update(id="small_round")),
        broken(lambda r: r["questions"][0]["options"][2].update(disease="brown_spot")),
        broken(lambda r: r["questions"][0]["options"][0].update(disease=None)),
        broken(lambda r: r["questions"][0].update(covers=["brown_spot"])),
        broken(lambda r: r["questions"].append(copy.deepcopy(r["questions"][0]))),
    ],
)
def test_malformed_bank_is_rejected(raw):
    with pytest.raises(vp.BankError):
        vp.parse_bank(raw, KNOWN)


# --- risk words and human requests ------------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("আমার ছেলে বিষ খেয়ে ফেলেছে", "health_emergency"),
        ("জমিতে কাজ করে বমি হচ্ছে", "health_emergency"),
        ("বিষ লাগছে মনে হয়", "health_emergency"),  # whole word
        ("my son swallowed something", "health_emergency"),
        ("কোন কীটনাশক দিব?", "chemical_question"),
        ("কোন ওষুধ দিমু ভাই", "chemical_question"),
        ("স্প্রে করবো কিনা", "chemical_question"),
        ("what dose of fungicide", "chemical_question"),
        ("পুরো জমি নষ্ট হয়ে যাচ্ছে", "whole_field"),
        ("the WHOLE field is dying", "whole_field"),
    ],
)
def test_risk_words_are_found(text, reason):
    assert vp.risk_reason(text) == reason


@pytest.mark.parametrize(
    "text",
    [
        "এই বিষয়ে একটু বলেন",  # "বিষয়" (topic) contains "বিষ" (poison) but is not it
        "ধানের পাতায় বাদামি দাগ",
        "কোন সার দিলে ভালো হবে",  # fertiliser is not a pesticide question
        "",
    ],
)
def test_harmless_text_is_not_a_risk(text):
    assert vp.risk_reason(text) is None


def test_risk_matching_ignores_unicode_normalisation_form():
    decomposed = unicodedata.normalize("NFD", "বিষ খেয়ে ফেলেছে")
    assert vp.risk_reason(decomposed) == "health_emergency"


@pytest.mark.parametrize(
    ("text", "expected"),
    [("আমি কৃষি কর্মকর্তার সাথে কথা বলতে চাই", True), ("can I talk to a person", True),
     ("পাতায় দাগ", False)],
)  # fmt: skip
def test_asks_for_human(text, expected):
    assert vp.asks_for_human(text) is expected


# --- scrubbing --------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text",
    [
        "আমার নম্বর +8801712345678 এ ফোন দেন",
        "আমার নম্বর ০১৭১২৩৪৫৬৭৮ এ ফোন দেন",
        "call 017 1234-5678 please",
        "নম্বর জিরো ওয়ান সেভেন ওয়ান টু থ্রি ফোর ফাইভ সিক্স সেভেন এইট",
    ],
)
def test_phone_numbers_are_masked_in_any_script(text):
    out = vp.scrub(text)
    assert vp.PHONE_MASK in out
    assert not re.search(r"\d{4}", out.translate(str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")))


def test_doses_and_short_numbers_are_kept():
    text = "বিঘা প্রতি ৫ কেজি পটাশ, ২ দিন পর আবার, এক দুই তিন গাছ"
    assert vp.scrub(text) == text


def test_spoken_digits_run_in_the_middle_and_short_runs():
    out = vp.scrub("নম্বর এক দুই তিন চার পাঁচ ছয় সাত, তারপর দাগ")
    assert out == f"নম্বর {vp.PHONE_MASK} তারপর দাগ"


def test_email_and_self_introduced_names_are_masked():
    out = vp.scrub("আমার নাম করিম মিয়া, ইমেইল karim@example.org। My name is Rahim Uddin")
    assert "করিম" not in out and "মিয়া" not in out and "karim@" not in out
    assert "Rahim" not in out and "Uddin" not in out
    assert out.count(vp.NAME_MASK) == 2 and vp.EMAIL_MASK in out


def test_scrub_handles_bad_input_whitespace_and_length():
    assert vp.scrub(None) == ""  # type: ignore[arg-type]
    assert vp.scrub("  ধানের   পাতা\n\tহলুদ ") == "ধানের পাতা হলুদ"
    assert len(vp.scrub("ক" * 5000)) == vp.MAX_TRANSCRIPT


@settings(max_examples=200, deadline=None)
@given(st.text(alphabet=st.sampled_from(list("০১২৩৪৫৬৭৮৯0123456789 -+abকখ")), max_size=80))
def test_scrub_never_leaks_a_long_digit_run(text):
    out = vp.scrub(text).translate(str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789"))
    assert not re.search(r"\d(?:[\s\-.]*\d){6,}", out)


# --- make_state -------------------------------------------------------------------------------------
def test_make_state_sanitises_untrusted_llm_output():
    s = vp.make_state(
        transcript=None,  # type: ignore[arg-type]
        intent="launch_missiles",
        candidates=["brown_spot", "covid", "brown_spot", 7, "rice_blast", "tungro", "ufra"],
        known=KNOWN,
    )
    assert s.intent == "other" and s.transcript == ""
    assert s.candidates == ("brown_spot", "rice_blast", "tungro")
    assert (
        vp.make_state(transcript="x", intent=3, candidates="brown_spot", known=KNOWN).candidates
        == ()
    )


@pytest.mark.parametrize(
    "kw", [{"asked": ("a", "b", "c")}, {"not_sure_count": -1}, {"not_sure_count": 101}]
)
def test_make_state_rejects_impossible_counters(kw):
    with pytest.raises(ValueError, match="impossible"):
        state(**kw)


# --- pick_question ----------------------------------------------------------------------------------
def test_pick_question_rules():
    assert vp.pick_question(("brown_spot", "rice_blast"), BANK, ()).id == "spot_shape"
    assert vp.pick_question(("rice_blast",), BANK, ()).id == "spot_shape"
    assert vp.pick_question(("rice_blast",), BANK, ("spot_shape",)) is None
    assert (
        vp.pick_question(("brown_spot", "ufra"), BANK, ()) is None
    )  # no question tells them apart
    assert vp.pick_question((), BANK, ()) is None
    assert vp.pick_question(("rice_blast",), BANK, ("x", "y")) is None  # budget used up


# --- next_action ------------------------------------------------------------------------------------
def test_risk_beats_everything_else():
    a = decide(transcript="কোন ওষুধ দিব", photo_status="diagnosed", photo_disease="brown_spot",
               photo_band="high")  # fmt: skip
    assert (a.action, a.reason) == ("escalate", "chemical_question")


@pytest.mark.parametrize(
    "kw", [{"intent": "ask_human"}, {"transcript": "কৃষি অফিসের কারো সাথে কথা বলব"}]
)
def test_human_request_escalates(kw):
    assert decide(**kw).action == "escalate"


def test_answer_with_a_disease_gives_advice():
    a = decide(answer=("spot_shape", "eye_shaped_grey"), asked=("spot_shape",))
    assert (a.action, a.disease, a.basis) == ("advise", "rice_blast", "answer")


@pytest.mark.parametrize(
    ("answer", "asked"),
    [
        (("no_such_question", "x"), ("no_such_question",)),
        (("spot_shape", "no_such_option"), ("spot_shape",)),
        (("spot_shape", "small_round"), ()),  # answering a question that was never asked
    ],
)
def test_invalid_answers_are_not_sure_never_advice(answer, asked):
    a = decide(answer=answer, asked=asked)
    assert (a.action, a.reason) == ("not_sure", "invalid_answer")


def test_dont_know_with_no_other_question_is_honest_not_sure_then_escalates():
    a = decide(answer=("spot_shape", "dont_know"), asked=("spot_shape",))
    assert (a.action, a.reason) == ("not_sure", "unresolved")
    b = decide(answer=("spot_shape", "dont_know"), asked=("spot_shape",), not_sure_count=1)
    assert (b.action, b.reason) == ("escalate", "repeated_not_sure")


def test_dont_know_asks_another_question_when_one_exists():
    raw = copy.deepcopy(RAW_BANK)
    second = copy.deepcopy(raw["questions"][0])
    second["id"] = "spot_colour"
    raw["questions"].append(second)
    bank = vp.parse_bank(raw, KNOWN)
    a = vp.next_action(state(answer=("spot_shape", "dont_know"), asked=("spot_shape",)), bank)
    assert (a.action, a.question_id) == ("ask", "spot_colour")


def test_confident_photo_gives_advice_with_band():
    a = decide(photo_status="diagnosed", photo_disease="brown_spot", photo_band="high")
    assert (a.action, a.disease, a.basis, a.band) == ("advise", "brown_spot", "photo", "high")


def test_medium_photo_asks_once_then_advises():
    a = decide(photo_status="diagnosed", photo_disease="brown_spot", photo_band="medium")
    assert (a.action, a.reason, a.question_id) == ("ask", "medium_confidence", "spot_shape")
    b = decide(photo_status="diagnosed", photo_disease="brown_spot", photo_band="medium",
               asked=("spot_shape",))  # fmt: skip
    assert (b.action, b.disease, b.band) == ("advise", "brown_spot", "medium")


def test_medium_photo_with_words_naming_another_disease_asks_about_both():
    a = decide(photo_status="diagnosed", photo_disease="rice_blast", photo_band="medium",
               candidates=["brown_spot", "rice_blast"])  # fmt: skip
    assert a.question_id == "spot_shape"


def test_healthy_photo():
    a = decide(photo_status="healthy", photo_band="high")
    assert (a.action, a.disease) == ("advise", "healthy")
    b = decide(photo_status="healthy", photo_band="high", candidates=["tungro"])
    assert (b.action, b.reason) == ("not_sure", "photo_words_conflict")


@pytest.mark.parametrize("reason", ["not_rice", "not_a_plant"])
def test_not_rice_is_out_of_scope(reason):
    a = decide(photo_status="not_sure", photo_reason=reason)
    assert (a.action, a.reason) == ("out_of_scope", reason)


def test_unclear_photo_without_words_is_not_sure_with_the_reason():
    assert decide(photo_status="not_sure", photo_reason="poor_image").reason == "poor_image"
    assert decide(photo_status="not_sure").reason == "photo_unclear"


def test_unclear_photo_but_clear_words_asks_by_words():
    a = decide(photo_status="not_sure", photo_reason="low_confidence", candidates=["sheath_rot"])
    assert (a.action, a.question_id) == ("ask", "sheath_position")


def test_diagnosed_without_a_disease_falls_back_to_words():
    a = decide(photo_status="diagnosed", photo_disease=None, candidates=["bakanae"])
    assert a.question_id == "tall_or_twisted"


def test_area_alerts_only_when_no_problem_is_described():
    assert decide(intent="ask_area_alerts").action == "area_alerts"
    assert decide(intent="ask_area_alerts", candidates=["ufra"]).action == "ask"


def test_words_only_paths():
    assert decide(candidates=["tungro", "bacterial_leaf_blight"]).question_id == "plant_height"
    one = decide(candidates=["tungro"], asked=("plant_height", "tip_pattern"))
    assert (one.action, one.disease, one.basis) == ("advise", "tungro", "words")
    two = decide(candidates=["brown_spot", "ufra"], asked=("a", "b"))
    assert (two.action, two.reason) == ("not_sure", "ambiguous")


def test_nothing_to_go_on_is_not_sure_then_escalates():
    assert decide().reason == "need_more_info"
    assert decide(not_sure_count=1).action == "escalate"


@settings(max_examples=300, deadline=None)
@given(
    transcript=st.text(max_size=120),
    intent=st.one_of(st.none(), st.text(max_size=20), st.sampled_from(sorted(vp.INTENTS))),
    candidates=st.lists(
        st.one_of(st.sampled_from(sorted(KNOWN)), st.text(max_size=10)), max_size=5
    ),
    photo=st.sampled_from([None, "diagnosed", "healthy", "not_sure"]),
    disease=st.one_of(st.none(), st.sampled_from(sorted(KNOWN))),
    band=st.sampled_from([None, "high", "medium"]),
    asked=st.lists(st.sampled_from(sorted(BANK)), max_size=2, unique=True),
    option=st.one_of(st.none(), st.tuples(st.sampled_from(sorted(BANK)), st.text(max_size=12))),
    not_sure=st.integers(0, 5),
)
def test_next_action_never_raises_and_stays_in_bounds(  # noqa: PLR0913
    transcript, intent, candidates, photo, disease, band, asked, option, not_sure
):
    s = vp.make_state(
        transcript=transcript, intent=intent, candidates=candidates, known=KNOWN,
        photo_status=photo, photo_disease=disease, photo_band=band, answer=option,
        asked=tuple(asked), not_sure_count=not_sure,
    )  # fmt: skip
    a = vp.next_action(s, BANK)
    assert a.action in vp.ACTIONS
    if a.action == "ask":
        assert a.question_id in BANK and a.question_id not in asked and len(asked) < vp.MAX_CLARIFY
    if a.action == "advise":
        assert a.disease in KNOWN | {vp.HEALTHY}
    if a.action == "not_sure":
        assert not_sure == 0  # a second not-sure always escalates
