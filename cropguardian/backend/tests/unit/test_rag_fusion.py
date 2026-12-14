"""RRF, page cap, gate, keyword query and retrieval metrics (spec 10.4, 10.11)."""

from __future__ import annotations

import pytest

from app.domain import rag_fusion as rf


def cand(cid, disease="tungro", page=1, cosine=None, source="s"):
    return rf.Candidate(cid, source, page, disease, cosine)


def test_query_is_structured_and_appends_the_question():
    q = rf.build_query("টুংরো রোগ", "Tungro", stage_bn="কুশি", question=" কী করব? ")
    assert q == "টুংরো রোগ Tungro ধান কুশি লক্ষণ প্রতিকার দমন ব্যবস্থাপনা কী করব?"
    assert "  " not in rf.build_query("", "", question="  ")


def test_keyword_query_drops_operators_duplicates_and_syntax():
    assert rf.keyword_query('ধান OR ধান -"সার" and & | ! a') == "ধান or সার"
    assert rf.keyword_query("") == "" == rf.keyword_query("!!! 😀")
    assert len(rf.keyword_terms(" ".join(f"w{i}" for i in range(500)))) == rf.MAX_KEYWORDS


def test_rrf_scores_order_and_ties():
    fused = rf.rrf([["a", "b"], ["b", "c"]])
    assert [i for i, _ in fused] == ["b", "a", "c"]
    assert dict(fused)["b"] == pytest.approx(1 / 62 + 1 / 61)
    assert [i for i, _ in rf.rrf([["z"], ["a"]])] == ["a", "z"]  # tie broken by id
    assert rf.rrf([["a", "a"]]) == rf.rrf([["a"]])  # a repeated id gains nothing
    assert rf.rrf([]) == [] == rf.rrf([[], []])
    with pytest.raises(ValueError):
        rf.rrf([["a"]], k=0)


def test_diversify_caps_each_page_and_skips_unknown_ids():
    cands = {c.id: c for c in [cand("a"), cand("b"), cand("c"), cand("d", page=2)]}
    assert rf.diversify(["a", "ghost", "b", "c", "d"], cands, max_per_page=2) == ["a", "b", "d"]
    assert rf.diversify(["a", "b"], cands, limit=1) == ["a"]
    other = {"a": cand("a"), "b": cand("b", source="t")}
    assert rf.diversify(["a", "b"], other, max_per_page=1) == ["a", "b"]  # page 1 of two sources
    for bad in ({"limit": -1}, {"max_per_page": 0}):
        with pytest.raises(ValueError):
            rf.diversify(["a"], cands, **bad)


@pytest.mark.parametrize(
    ("top", "disease", "passed", "reason"),
    [
        ([cand("a"), cand("b")], "tungro", True, "disease_support"),
        ([cand("a", cosine=0.5)], "tungro", True, "score"),
        ([cand("a", cosine=0.4)], "tungro", False, "kb_gap"),
        ([cand("a")], "tungro", False, "kb_gap"),
        # a high score on text about something else must never pass
        ([cand("a", "general", cosine=0.99)] * 3, "tungro", False, "kb_gap"),
        ([cand("a", cosine=0.9)], None, True, "score"),
        ([], "tungro", False, "kb_gap"),
    ],
)
def test_gate(top, disease, passed, reason):
    got = rf.gate(top, disease, 0.45)
    assert (got.passed, got.reason) == (passed, reason)


def test_metrics():
    ranked = ["a", "b", "c"]
    assert rf.recall_at(ranked, ["b", "x"], 3) == 0.5
    assert rf.recall_at(ranked, ["c"], 2) == 0.0
    assert rf.hit_at(ranked, ["x", "b"], 2) == 1.0 and rf.hit_at(ranked, ["c"], 2) == 0.0
    assert rf.reciprocal_rank(ranked, ["c", "b"], 3) == 0.5
    assert rf.reciprocal_rank(ranked, ["c"], 2) == 0.0
    for fn in (rf.recall_at, rf.hit_at, rf.reciprocal_rank):
        with pytest.raises(ValueError):
            fn(ranked, [], 3)
