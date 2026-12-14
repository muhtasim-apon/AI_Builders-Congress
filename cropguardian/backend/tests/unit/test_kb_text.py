"""Pure ingestion text steps (spec 10.2; CC-45). Every branch, including invalid input."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from app.domain import kb_text as kt

KB = Path(__file__).resolve().parents[3] / "kb"
words = lambda s: len(s.split())  # noqa: E731 - stand-in tokenizer for tests

UNICODE_BN = "ধানের পাতায় ছোট ছোট দাগ দেখা যায়। আক্রান্ত গাছের পাতা পুড়ে যাওয়ার মত দেখায়।"
# What a SutonnyMJ/Bijoy PDF extracts as: Latin letters standing in for Bangla glyphs.
LEGACY_FONT = "avbi cvZvq †QvU †QvU `vM †`Lv hvq| AvµvšÍ Mv‡Qi cvZv cy‡o hvIqvi gZ †`Lvq|"


# -- page triage ---------------------------------------------------------------------------------
def test_unicode_bangla_page_is_used_as_text():
    assert kt.bengali_ratio(UNICODE_BN) > 0.9
    assert kt.page_status(UNICODE_BN, "bn") == "text"


def test_legacy_font_page_goes_to_ocr_never_indexed():
    assert kt.bengali_ratio(LEGACY_FONT) < kt.MIN_BENGALI_RATIO
    assert kt.page_status(LEGACY_FONT, "bn") == "needs_ocr"


def test_english_doc_is_not_judged_by_bengali_ratio():
    text = "Rice blast lesions are diamond shaped with grey centres on the leaf blade."
    assert kt.page_status(text, "en") == "text"


@pytest.mark.parametrize("text", ["", "   ", "১২ ৩", None, "— 3 —"])
def test_empty_or_number_only_page_needs_ocr(text):
    assert kt.page_status(text, "bn") == "needs_ocr"
    assert kt.bengali_ratio(text) == 0.0 or kt.page_status(text, "en") == "needs_ocr"


@pytest.mark.parametrize(
    ("confidence", "expected"),
    [(None, "needs_manual"), (float("nan"), "needs_manual"), (69.9, "needs_manual"),
     (70.0, "text"), (96.0, "text")],
)  # fmt: skip
def test_ocr_confidence_threshold(confidence, expected):
    assert kt.ocr_status(confidence) == expected


# -- normalisation -------------------------------------------------------------------------------
def test_normalise_nfc_spaces_and_blank_lines():
    decomposed = "কো"  # ক + ো decomposed? (U+09CB is precomposed; NFC keeps it stable)
    raw = "  ধান  পাতা \r\n\r\n\r\n\r\n  দাগ\t\t" + decomposed
    out = kt.normalise(raw)
    assert out == "ধান পাতা\n\nদাগ " + kt.unicodedata.normalize("NFC", decomposed)
    assert kt.normalise(None) == ""


def test_nfc_composes_split_vowel_signs():
    split = "কো"  # ক + ে + া  -> NFC composes to ক + ো
    assert kt.normalise(split) == "কো"


def test_match_form_unifies_digits_but_display_keeps_them():
    assert kt.match_form("প্রতি লিটারে ২.৫ গ্রাম\nPer") == "প্রতি লিটারে 2.5 গ্রাম per"
    assert "২.৫" in kt.normalise("২.৫")


def test_strip_repeated_headers_footers_and_page_numbers():
    pages = [
        "বিআরআরআই ফ্যাক্ট শীট\nলক্ষণ: পাতায় দাগ\n১",
        "বিআরআরআই ফ্যাক্ট শীট\nপ্রতিকার: সুষম সার\n- 2 -",
        "বিআরআরআই ফ্যাক্ট শীট\nআবহাওয়া: আর্দ্রতা বেশি\n৩",
    ]
    out = kt.strip_repeated(pages)
    assert out == ["লক্ষণ: পাতায় দাগ", "প্রতিকার: সুষম সার", "আবহাওয়া: আর্দ্রতা বেশি"]


def test_strip_repeated_single_page_keeps_header_line():
    assert kt.strip_repeated(["শিরোনাম\nলেখা\n৭"]) == ["শিরোনাম\nলেখা"]
    assert kt.strip_repeated([]) == []


def test_empty_pages_do_not_count_towards_repeats():
    # page 2 is image-only (excluded): page 1's body must survive (bug found 14 Dec)
    assert kt.strip_repeated(["ধান পাতা\nদাগ", ""]) == ["ধান পাতা\nদাগ", ""]
    pages = ["শিরোনাম\nএক", "", "শিরোনাম\nদুই"]
    assert kt.strip_repeated(pages) == ["এক", "", "দুই"]


def test_line_on_fewer_than_half_the_pages_is_kept():
    pages = ["এক\nভাগ", "দুই\nভাগ", "তিন", "চার", "পাঁচ"]
    assert kt.strip_repeated(pages)[0] == "এক\nভাগ"  # 'ভাগ' on 2/5 < 50 %


# -- chunking ------------------------------------------------------------------------------------
def test_chunk_respects_max_and_keeps_heading_and_page():
    body = " ".join(f"w{i}" for i in range(260))
    pages = ["লক্ষণ:\n" + body, "প্রতিকার:\n" + body]
    chunks = kt.chunk(pages, words, min_tokens=100, max_tokens=200, overlap=20)
    assert all(c.tokens <= 200 for c in chunks)
    assert chunks[0].heading_path == ("লক্ষণ",) and chunks[0].page == 1
    assert chunks[-1].heading_path == ("প্রতিকার",) and chunks[-1].page == 2
    assert sum(c.text.count("w259") for c in chunks) >= 2  # both pages fully present


def test_chunk_overlap_carries_context_between_chunks():
    pages = [" ".join(f"t{i}" for i in range(300))]
    chunks = kt.chunk(pages, words, min_tokens=100, max_tokens=150, overlap=10)
    first_tail = chunks[0].text.split()[-10:]
    assert chunks[1].text.split()[:10] == first_tail


def test_short_section_is_not_cut_at_a_heading():
    pages = ["লক্ষণ:\nছোট লেখা।\nপ্রতিকার:\nআরও ছোট লেখা।"]
    chunks = kt.chunk(pages, words, min_tokens=100, max_tokens=200, overlap=10)
    assert len(chunks) == 1 and "আরও" in chunks[0].text


def test_overlong_line_split_by_sentence_then_words():
    sentence = " ".join(["শব্দ"] * 30) + "।"
    giant = " ".join(["x"] * 70)  # one sentence longer than max
    chunks = kt.chunk([sentence + " " + sentence + " " + giant], words,
                      min_tokens=20, max_tokens=40, overlap=5)  # fmt: skip
    assert chunks and all(c.tokens <= 40 for c in chunks)
    assert sum(c.text.count("x") for c in chunks) >= 70


@pytest.mark.parametrize(("mn", "mx", "ov"), [(100, 50, 10), (100, 200, 100), (100, 200, -1)])
def test_chunk_rejects_bad_sizes(mn, mx, ov):
    with pytest.raises(ValueError):
        kt.chunk(["a"], words, min_tokens=mn, max_tokens=mx, overlap=ov)


def test_chunk_of_empty_pages_is_empty():
    assert kt.chunk(["", "   \n  "], words) == []


def test_heading_detection():
    assert kt._is_heading("লক্ষণ:") and kt._is_heading("# Symptoms")
    assert not kt._is_heading("পাতায় দাগ দেখা যায়। কারণ:")  # sentence, not a heading
    assert not kt._is_heading("x" * 81 + ":")


# -- tagging -------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def taxonomy():
    return yaml.safe_load((KB / "taxonomy_synonyms.yaml").read_text(encoding="utf-8"))["diseases"]


def test_committed_taxonomy_builds_an_unambiguous_index(taxonomy):
    index = kt.synonym_index(taxonomy)
    assert index[kt.match_form("পাতাপোড়া")] == "bacterial_leaf_blight"
    assert set(index.values()) == set(taxonomy)


def test_taxonomy_entries_name_their_provenance(taxonomy):
    for key, entry in taxonomy.items():
        assert entry["bn"] and entry["en"], key
        assert set(entry["provenance"]) <= {"kb_title", "kb_name", "file_name", "app_i18n"}, key


def test_ambiguous_synonym_is_refused():
    with pytest.raises(ValueError, match="two diseases"):
        kt.synonym_index({"a": {"bn": ["দাগ"]}, "b": {"en": [], "bn": ["দাগ"]}})


def test_synonym_index_skips_empty_names():
    assert kt.synonym_index({"a": {"bn": ["", "  "], "en": None}}) == {}


def test_tag_disease_longest_name_and_majority(taxonomy):
    index = kt.synonym_index(taxonomy)
    text = "ধানের ফোস্কা দাগ রোগ হলে... ফোস্কা দাগ বাড়ে। বাদামি দাগ রোগ নয়।"
    assert kt.tag_disease(text, index) == "leaf_scald"
    assert kt.tag_disease("Kholpora rog in Aman", index) == "sheath_blight"


def test_tag_disease_general_and_excluded(taxonomy):
    index = kt.synonym_index(taxonomy)
    assert kt.tag_disease("সুষম মাত্রায় সার দিন।", index) == "general"
    assert kt.tag_disease("সুস্থ পাতা", index, exclude=frozenset({"healthy"})) == "general"
    assert kt.tag_disease("ব্লাস্টার", index) == "general"  # no partial-word match


@pytest.mark.parametrize(
    ("text", "heading", "topic"),
    [("পাতায় দাগ", ("রোগের লক্ষণ",), "symptom"),
     ("বেশি আর্দ্রতায় রোগ বাড়ে", (), "weather"),
     ("ছত্রাক থেকে হয়", (), "cause"),
     ("রোগ প্রতিরোধী জাত লাগান", (), "prevention"),
     ("পটাশ সার দিন", (), "cultural"),
     ("Wear gloves for safety", (), "safety"),
     ("সাধারণ পরিচিতি", (), "overview")],
)  # fmt: skip
def test_tag_topic(text, heading, topic):
    assert kt.tag_topic(text, heading) == topic
    assert topic in kt.TOPICS


# -- brand terms (validator V8; extend, never shrink) ---------------------------------------------
def test_brand_terms_file_keeps_every_term_the_validator_blocks_today():
    from app.domain.advice_validator import BLOCKED_TERMS

    data = yaml.safe_load((KB / "brand_terms.yaml").read_text(encoding="utf-8"))
    listed = {
        term.lower()
        for group in ("class_words", "products", "actives")
        for lang in ("bn", "en")
        for term in data[group][lang]
    }
    assert set(BLOCKED_TERMS) <= listed
