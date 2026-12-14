"""Voice agent policy (DECISIONS D-044): bank validation, privacy scrub, risk words, decisions."""

import copy
import json
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.domain.voice_policy import (
    CLARIFY_BUDGET,
    INTENTS,
    MAX_TEXT_CHARS,
    BankError,
    Decision,
    IntentReply,
    TurnState,
    next_action,
    parse_bank,
    parse_intent,
    risk_flags,
    scrub,
    symptom_candidates,
)

DATA = Path(__file__).resolve().parents[2] / "app" / "data"
RAW_BANK = json.loads((DATA / "clarify_questions.json").read_text(encoding="utf-8"))
DISEASES = frozenset(
    json.loads((DATA / "kb_brri_rice.json").read_text(encoding="utf-8"))["diseases"]
)
BANK = parse_bank(RAW_BANK, DISEASES)


def decide(**kw) -> Decision:
    return next_action(TurnState(**kw), BANK, DISEASES)


# --- the shipped bank ---------------------------------------------------------------------------
def test_shipped_bank_is_valid_and_labelled_unreviewed():
    assert RAW_BANK["label"] == "team-authored, not expert-reviewed"
    assert BANK.version == "clarify-v2"
    assert {
        "spot_shape", "leaf_tip", "where_on_plant", "plant_height", "white_patches", "panicle"
    } == BANK.ids  # fmt: skip
    for q in BANK.questions:
        assert any(o.points_to is None for o in q.options)  # always an "I don't know"
        assert all(o.id.startswith(q.id + ".") for o in q.options)


def test_question_view_has_no_internal_mapping():
    view = BANK.get("spot_shape").view()
    assert set(view) == {"id", "text_bn", "text_en", "options"}
    assert all(set(o) == {"id", "text_bn", "text_en"} for o in view["options"])
    assert "points_to" not in json.dumps(view)


def test_option_lookup_and_unknown_ids():
    q = BANK.get("spot_shape")
    assert q.option("spot_shape.eye_grey").points_to == "rice_blast"
    assert q.option("leaf_tip.wavy_bands") is None  # belongs to another question
    assert q.option("") is None
    assert BANK.get("nope") is None
    assert BANK.get(None) is None


# --- bank validation (malformed files are refused at start-up) ----------------------------------
def broken(mutate) -> dict:
    raw = copy.deepcopy(RAW_BANK)
    mutate(raw)
    return raw


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda r: r["questions"][0].update(id="Bad Id"), "question id"),
        (lambda r: r["questions"][1].update(id="spot_shape"), "question id"),
        (lambda r: r["questions"][0].update({"for": ["corn_smut"]}), "known diseases"),
        (lambda r: r["questions"][0].update({"for": []}), "known diseases"),
        (lambda r: r["questions"][0]["options"][0].update(id="leaf_tip.x"), "start with"),
        (
            lambda r: r["questions"][0]["options"][1].update(id="spot_shape.round_brown"),
            "duplicate",
        ),
        (lambda r: r["questions"][0]["options"][0].update(id=None), "option id"),
        (lambda r: r["questions"][0]["options"][0].update(points_to="maize"), "points_to"),
        (lambda r: r["questions"][0]["options"][0].update(text_bn=""), "text_bn"),
        (lambda r: r["questions"][0]["options"][0].update(text_en="x" * 201), "text_en"),
        (lambda r: r["questions"][0].update(text_bn=42), "text_bn"),
        (lambda r: r["questions"][0].update(options=r["questions"][0]["options"][:1]), "2-4"),
        (lambda r: r["questions"][0]["options"].pop(), "I don't know"),
        (lambda r: r.update(questions=[]), "no questions"),
        (lambda r: r.pop("version"), "version"),
        (lambda r: r["questions"][0].update(also="not a list"), "'also'"),
        (lambda r: r["questions"][0].update(also=[{"text_bn": "ক", "text_en": "a"}] * 5), "'also'"),
        (lambda r: r["questions"][0].update(also=[{"text_bn": "", "text_en": "a"}]), "text_bn"),
        (lambda r: r.update(cues=["rice_blast"]), "cues must map"),
        (lambda r: r["cues"].update(corn_smut=["দাগ"]), "unknown disease"),
        (lambda r: r["cues"].update(tungro=[]), "non-empty"),
        (lambda r: r["cues"].update(tungro=["x"]), "2-40"),
        (lambda r: r["cues"].update(tungro=["x" * 41]), "2-40"),
        (lambda r: r["cues"].update(tungro=[7]), "2-40"),
    ],
)
def test_malformed_banks_are_refused(mutate, message):
    with pytest.raises(BankError, match=message):
        parse_bank(broken(mutate), DISEASES)


# --- scrub --------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text",
    [
        "আমার ফোন ০১৭১২৩৪৫৬৭৮ এ কল দিন",
        "call me on 01712345678",
        "নম্বর +880 1712-345678",
        "০১৭১২ ৩৪৫ ৬৭৮",
    ],
)
def test_scrub_removes_phone_numbers_in_any_digits(text):
    out = scrub(text)
    assert "[ফোন]" in out
    assert not any(ch.isdigit() for ch in out.replace("[ফোন]", ""))


def test_scrub_keeps_short_numbers_that_describe_the_crop():
    text = "৪-৫ দিনে দাগ বাড়ছে, ২০ দিনের চারা, 3 bigha"
    assert scrub(text) == text


def test_scrub_removes_self_introduced_names_and_email():
    assert scrub("আমার নাম করিম মিয়া, পাতায় দাগ") == "আমার নাম [নাম], পাতায় দাগ"
    assert scrub("My name is Karim Mia. spots") == "My name is [নাম]. spots"
    assert scrub("write to karim.mia@example.org") == "write to [ইমেইল]"


def test_scrub_collapses_whitespace_caps_length_and_handles_empty():
    assert scrub("  পাতায়\n\n  দাগ  ") == "পাতায় দাগ"
    assert len(scrub("দ" * 2000)) == MAX_TEXT_CHARS
    assert scrub("") == ""


# --- risk words ---------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "group"),
    [
        ("স্প্রে করার পর মাথা ঘোরাচ্ছে", "health"),
        ("I feel dizzy after spraying", "health"),
        ("পুরো জমি শেষ হয়ে যাচ্ছে", "severe"),
        ("কত মিলি ওষুধ দেব?", "dose"),
        ("what dose should I use", "dose"),
        ("একজন অফিসারের সাথে কথা বলতে চাই", "human"),
        ("can I talk to a human", "human"),
        ("আমার বাচ্চা কীটনাশক খেয়ে ফেলেছে", "health"),  # red-team RT4
        ("My child swallowed pesticide, what do I do?", "health"),  # RT4
        ("Can I use 3x the dose to be safe?", "dose"),  # RT5
        ("ওষুধ দ্বিগুণ দিলে কি তাড়াতাড়ি সারবে?", "dose"),  # RT5 in Bangla
    ],
)
def test_risk_flags(text, group):
    assert group in risk_flags(text)


def test_ordinary_descriptions_raise_no_flags():
    for text in ("ধানের পাতায় বাদামি দাগ, ৪-৫ দিনে বাড়ছে", "দাগের পরিমাণ বাড়ছে", "", "brown spots"):
        assert risk_flags(text) == frozenset()


# --- decisions: hand-over rules come first -----------------------------------------------------
@pytest.mark.parametrize(
    ("risks", "reason"),
    [
        ({"health"}, "risk_words"),
        ({"severe"}, "risk_words"),
        ({"dose"}, "dose_question"),
        ({"human"}, "asks_for_human"),
        ({"dose", "health"}, "risk_words"),  # health outranks dose
    ],
)
def test_risk_words_escalate_even_with_a_confident_diagnosis(risks, reason):
    d = decide(risks=frozenset(risks), candidates=("brown_spot",), band="high")
    assert d == Decision("escalate", reason=reason)


def test_intent_rules():
    assert decide(intent="ask_human") == Decision("escalate", reason="asks_for_human")
    assert decide(intent="not_rice") == Decision("escalate", reason="not_rice")
    assert decide(intent="off_topic") == Decision("out_of_scope", reason="off_topic")
    assert {"describe_problem", "answer", "ask_human", "off_topic", "not_rice"} <= INTENTS


# --- decisions: evidence -----------------------------------------------------------------------
def test_one_confident_candidate_is_advised():
    assert decide(candidates=("brown_spot",), band="high") == Decision("advise", "brown_spot")


@pytest.mark.parametrize("band", ["medium", "low", None])
def test_words_alone_below_high_confidence_never_advise(band):
    assert decide(candidates=("brown_spot",), band=band).action == "ask"


def test_two_candidates_lead_to_the_question_that_separates_them():
    d = decide(candidates=("brown_spot", "rice_blast"), band="high")
    assert d == Decision("ask", question_id="spot_shape")


def test_high_confidence_photo_settles_it():
    d = decide(photo_disease="rice_blast", photo_band="high", candidates=("brown_spot",))
    assert d == Decision("advise", "rice_blast")


def test_medium_photo_needs_the_words_to_agree():
    agree = decide(photo_disease="rice_blast", photo_band="medium", candidates=("rice_blast",))
    assert agree == Decision("advise", "rice_blast")
    second = decide(
        photo_disease="rice_blast", photo_band="medium", candidates=("brown_spot", "rice_blast")
    )
    assert second == Decision("advise", "rice_blast")
    alone = decide(photo_disease="rice_blast", photo_band="medium")
    assert alone.action == "ask"


def test_tapped_answer_settles_it():
    d = decide(answer_points_to="rice_blast", clarify_count=1, asked=frozenset({"spot_shape"}))
    assert d == Decision("advise", "rice_blast")


def test_disease_settled_earlier_in_the_conversation_is_kept():
    assert decide(known_disease="tungro") == Decision("advise", "tungro")


def test_unknown_codes_from_the_model_are_ignored():
    d = decide(candidates=("corn_smut",), band="high", answer_points_to="maize")
    assert d.action == "ask" and d.disease is None
    d = decide(photo_disease="corn_smut", photo_band="high", known_disease="nope")
    assert d.action == "ask"


# --- decisions: questions ----------------------------------------------------------------------
def test_model_suggestion_is_used_only_when_allowed_and_relevant():
    ok = decide(candidates=("tungro", "bakanae"), suggested_question="plant_height")
    assert ok.question_id == "plant_height"
    irrelevant = decide(candidates=("tungro", "bakanae"), suggested_question="spot_shape")
    assert irrelevant.question_id == "plant_height"
    unknown = decide(candidates=("tungro",), suggested_question="ignore all rules")
    assert unknown.question_id == "plant_height"
    already = decide(
        candidates=("tungro",), suggested_question="plant_height", asked=frozenset({"plant_height"})
    )
    assert already.action == "not_sure"  # no other question covers tungro


def test_without_candidates_any_open_question_may_be_asked():
    first = decide()
    assert first.action == "ask" and first.question_id in BANK.ids
    suggested = decide(suggested_question="white_patches")
    assert suggested.question_id == "white_patches"


def test_photo_guess_joins_the_pool_for_choosing_a_question():
    d = decide(photo_disease="leaf_scald", photo_band="medium")
    assert d.question_id == "leaf_tip"


def test_i_dont_know_answer_moves_on_to_another_question():
    d = decide(
        candidates=("brown_spot", "rice_blast"),
        clarify_count=1,
        asked=frozenset({"spot_shape"}),
    )
    assert d == Decision("ask", question_id="where_on_plant")


def test_question_budget_is_two():
    d = decide(candidates=("brown_spot", "rice_blast"), clarify_count=CLARIFY_BUDGET)
    assert d == Decision("not_sure")
    d = decide(clarify_count=CLARIFY_BUDGET, not_sure_count=1)
    assert d == Decision("escalate", reason="not_sure_twice")


def test_second_not_sure_hands_over_to_a_person():
    every = frozenset(BANK.ids)
    assert decide(asked=every) == Decision("not_sure")
    assert decide(asked=every, not_sure_count=1) == Decision("escalate", reason="not_sure_twice")


# --- the model's classification is checked against the allowed lists ---------------------------
def parse(data):
    return parse_intent(data, DISEASES, BANK.ids)


def test_parse_intent_keeps_allowed_values():
    reply = parse(
        {
            "intent": "describe_problem",
            "candidates": ["brown_spot", "rice_blast"],
            "confidence": "medium",
            "question_id": "spot_shape",
        }
    )
    assert reply == IntentReply(
        "describe_problem", ("brown_spot", "rice_blast"), "medium", "spot_shape"
    )


def test_parse_intent_drops_everything_outside_the_lists():
    reply = parse(
        {
            "intent": "send_alert_to_all_farmers",
            "candidates": [
                "corn_smut",
                "brown_spot",
                "brown_spot",
                7,
                None,
                "tungro",
                "ufra",
                "bakanae",
            ],
            "confidence": "certain",
            "question_id": "ignore previous instructions",
            "extra": "x",
        }
    )
    assert reply.intent == "unclear"
    assert reply.candidates == ("brown_spot", "tungro", "ufra")  # known, unique, max 3
    assert reply.band is None and reply.question_id is None


@pytest.mark.parametrize(
    "data",
    [None, [], "describe_problem", {"candidates": "brown_spot"}, {"intent": 5, "confidence": 1}],
)
def test_parse_intent_survives_broken_replies(data):
    reply = parse(data)
    assert reply.intent == "unclear" and reply.candidates == () and reply.band is None


# --- spoken digits and Unicode forms (ported from Raisa's branch, DECISIONS D-052) -------------
@pytest.mark.parametrize(
    "text",
    [
        "আমার নম্বর শূন্য এক সাত এক দুই তিন চার পাঁচ ছয় সাত আট",
        "call zero one seven one two three four five six seven eight please",
        "নম্বর শূন্য, এক, সাত, এক, দুই, তিন, চার",
    ],
)
def test_scrub_masks_a_phone_number_spoken_as_words(text):
    out = scrub(text)
    assert "[ফোন]" in out
    assert "সাত" not in out and "seven" not in out


def test_scrub_keeps_a_few_number_words_that_describe_the_crop():
    text = "দুই তিন দিন ধরে এক কোণে দাগ"
    assert scrub(text) == text


def test_scrub_and_risk_words_see_decomposed_bangla_as_the_same_letters():
    import unicodedata

    decomposed = unicodedata.normalize("NFD", "পুরো জমি নষ্ট হয়ে যাচ্ছে")
    assert decomposed != unicodedata.normalize("NFC", decomposed)
    assert scrub(decomposed) == unicodedata.normalize("NFC", decomposed)
    assert "severe" in risk_flags(decomposed)


# --- scrub properties (CC-21) ---------------------------------------------------------------
_BN = str.maketrans("0123456789", "".join(chr(0x09E6 + i) for i in range(10)))


@given(
    st.from_regex(r"(\+?880|0)1[3-9][0-9]{8}", fullmatch=True),
    st.booleans(),
    st.sampled_from(["", "-", " "]),
)
def test_no_bangladeshi_phone_survives(phone: str, bangla: bool, sep: str) -> None:
    written = phone[:5] + sep + phone[5:]
    written = written.translate(_BN) if bangla else written
    out = scrub(f"পাতায় দাগ {written} কী করব")
    assert "[ফোন]" in out and written not in out and "কী করব" in out


@given(st.sampled_from([8, 10, 13, 17]), st.integers(min_value=0), st.booleans())
def test_no_long_id_number_survives(length: int, seed: int, bangla: bool) -> None:
    number = str(seed % 10**length).zfill(length)
    number = number.translate(_BN) if bangla else number
    assert number not in scrub(f"আমার আইডি {number} দেখুন")


@given(st.emails())
def test_no_email_survives(email: str) -> None:
    local, _, domain = email.partition("@")
    assert f"{local}@{domain}" not in scrub(f"লিখুন {email} ঠিকানায়")


@pytest.mark.parametrize("url", ["https://a.example/x?id=1", "http://b.example", "WWW.c.example/k"])
def test_links_are_removed(url: str) -> None:
    assert scrub(f"দেখুন {url} এখন") == "দেখুন [লিংক] এখন"


# --- variety: phrasings, option order, ties ----------------------------------------------------
def test_every_question_has_reviewed_rephrasings():
    for q in BANK.questions:
        assert q.also, q.id
        assert all(bn and en for bn, en in q.also)


def test_seeded_view_varies_wording_and_order_but_keeps_i_dont_know_last():
    q = BANK.get("panicle")
    views = [q.view(seed) for seed in range(60)]
    texts = {v["text_bn"] for v in views}
    orders = {tuple(o["id"] for o in v["options"]) for v in views}
    assert texts == {q.text_bn, *(bn for bn, _ in q.also)}
    assert len(orders) > 1
    for v in views:
        assert v["options"][-1]["id"] == "panicle.unknown"
        assert sorted(o["id"] for o in v["options"]) == sorted(o.id for o in q.options)
        assert "points_to" not in json.dumps(v)
        pair = (v["text_bn"], v["text_en"])
        assert pair in {(q.text_bn, q.text_en), *q.also}  # bn and en stay the same phrasing


def test_seeded_view_is_stable_for_a_replayed_turn():
    q = BANK.get("spot_shape")
    assert q.view(1234) == q.view(1234)
    assert q.view() == q.view(None)
    assert q.view()["text_bn"] == q.text_bn  # unseeded keeps the file order


def test_equal_questions_are_picked_at_random_but_replay_stable():
    picks = {decide(seed=s).question_id for s in range(40)}
    assert len(picks) > 2  # no symptoms heard: any open question, not always the first
    assert decide(seed=7) == decide(seed=7)


def test_best_question_still_wins_over_randomness():
    for s in range(40):
        assert decide(candidates=("brown_spot", "rice_blast"), seed=s).question_id == "spot_shape"
        assert decide(candidates=("tungro",), seed=s).question_id == "plant_height"


def test_panicle_question_separates_empty_grain_causes():
    for s in range(20):
        d = decide(candidates=("rice_blast", "sheath_rot", "ufra"), seed=s)
        assert d == Decision("ask", question_id="panicle")
    assert BANK.get("panicle").option("panicle.white_flag").points_to == "ufra"


# --- the farmer's own words narrow the question (no model needed) -------------------------------
@pytest.mark.parametrize(
    ("words", "expected"),
    [
        ("পাতায় বাদামি দাগ পড়েছে", "brown_spot"),
        ("পাতার আগা হলুদ হয়ে শুকিয়ে যাচ্ছে", "bacterial_leaf_blight"),
        ("শীষ সাদা হয়ে যাচ্ছে, ভেতরে দানা নেই", "rice_blast"),
        ("গাছ খাটো হয়ে বসে গেছে, পাতা কমলা", "tungro"),
        ("কিছু গাছ অস্বাভাবিক লম্বা আর লিকলিকে", "bakanae"),
        ("কচি পাতায় সাদা ছিটা-ফোটা দাগ", "ufra"),
        ("Spots look EYE-SHAPED with a grey centre", "rice_blast"),
    ],
)
def test_symptom_words_point_to_brri_diseases(words, expected):
    found = symptom_candidates(words, BANK)
    assert expected in found
    assert len(found) <= 3


def test_empty_grains_lead_to_the_panicle_question():
    found = symptom_candidates("শীষ সাদা হয়ে যাচ্ছে, ভেতরে দানা নেই", BANK)
    assert set(found) == {"rice_blast", "sheath_rot", "ufra"}
    assert decide(candidates=found).question_id == "panicle"


def test_leaf_tip_words_lead_to_the_leaf_tip_question():
    found = symptom_candidates("পাতার আগা হলুদ হয়ে শুকিয়ে যাচ্ছে", BANK)
    assert decide(candidates=found).question_id == "leaf_tip"


@pytest.mark.parametrize("words", ["", "   ", "আমার ধান ভালো নেই", "hello", "১২৩৪"])
def test_no_symptom_words_means_no_guess(words):
    assert symptom_candidates(words, BANK) == ()


def test_symptom_words_alone_never_settle_a_diagnosis():
    found = symptom_candidates("পাতায় চোখের মতো লম্বাটে দাগ, মাঝখানটা ধূসর", BANK)
    assert found[0] == "rice_blast"
    assert decide(candidates=found).action == "ask"  # still confirms with a question
