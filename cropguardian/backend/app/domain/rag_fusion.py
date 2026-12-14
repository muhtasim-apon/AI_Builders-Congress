"""Hybrid retrieval maths (spec 10.4, 10.11). Pure: no DB, network, model or clock.

- `build_query`: the structured query text (never free text alone).
- `keyword_query`: an OR-query for `websearch_to_tsquery('simple', ...)`; plain AND over a dozen
  structured words would match nothing, so the words are joined with `or`.
- `rrf`: reciprocal rank fusion, k = 60.
- `diversify`: top-k with a cap on chunks from one source page.
- `gate`: proceed only with >= 2 chunks of the diagnosed disease, or >= 1 and a best cosine >=
  rag_min_score. The score never passes alone: e5 cosines of off-topic questions overlap those of
  real ones (D-060), so it cannot show that a passage is about this disease.
- `recall_at`, `hit_at`, `reciprocal_rank`: retrieval metrics for the golden set.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

RRF_K = 60
CANDIDATES = 20  # per ranker, before fusion
TOP_K = 8
SPEC_MAX_PER_PAGE = 2  # spec 10.4, written for 300-500 token chunks
# Our factsheets are 1-2 pages hand-split into up to 5 short topic chunks per page: a cap of 2 drops
# the management passage (measured: runs/eval/retrieval-*.json), so the cap is 5 (D-060).
MAX_PER_PAGE = 5
MIN_DISEASE_SUPPORT = 2
MAX_KEYWORDS = 32  # bounds the tsquery size whatever the question length
STRUCTURED_BN = "ধান লক্ষণ প্রতিকার দমন ব্যবস্থাপনা"
_WORD = re.compile(r"[ঀ-৿]+|[A-Za-z0-9]+")
# websearch_to_tsquery treats these as operators: never pass them on as search words
_OPERATORS = frozenset({"or", "and", "not"})


@dataclass(frozen=True)
class Candidate:
    id: str
    source_id: str
    page: int
    disease: str
    cosine: float | None = None  # None when only the keyword ranker found it


@dataclass(frozen=True)
class Gate:
    passed: bool
    reason: str  # score | disease_support | kb_gap
    best_cosine: float | None
    disease_support: int


def build_query(disease_bn: str, disease_en: str, *, stage_bn: str = "", question: str = "") -> str:
    """`{disease_bn} {disease_en} ধান {stage_bn} লক্ষণ প্রতিকার দমন ব্যবস্থাপনা` (+ question)."""
    parts = [disease_bn, disease_en, STRUCTURED_BN.split()[0], stage_bn, *STRUCTURED_BN.split()[1:]]
    if question.strip():
        parts.append(question.strip())
    return " ".join(p.strip() for p in parts if p and p.strip())


def keyword_terms(text: str) -> list[str]:
    """Distinct search words (Bangla runs or ASCII words, 2+ chars, operators dropped), in order."""
    seen: dict[str, None] = {}
    for word in _WORD.findall(text or ""):
        low = word.lower()
        if len(low) > 1 and low not in _OPERATORS:
            seen.setdefault(low, None)
        if len(seen) >= MAX_KEYWORDS:
            break
    return list(seen)


def keyword_query(text: str) -> str:
    """`a or b or c` for websearch_to_tsquery; '' when there is nothing to search for."""
    return " or ".join(keyword_terms(text))


def rrf(rankings: Sequence[Sequence[str]], k: int = RRF_K) -> list[tuple[str, float]]:
    """Fused (id, score), best first; ties broken by id so the order is deterministic."""
    if k < 1:
        raise ValueError("k must be >= 1")
    scores: dict[str, float] = {}
    for ranking in rankings:
        seen: set[str] = set()
        for rank, cid in enumerate(ranking, start=1):
            if cid in seen:  # a ranker listing an id twice must not double its weight
                continue
            seen.add(cid)
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


def diversify(
    ranked: Sequence[str],
    candidates: Mapping[str, Candidate],
    *,
    limit: int = TOP_K,
    max_per_page: int = MAX_PER_PAGE,
) -> list[str]:
    """First `limit` ids in rank order, at most `max_per_page` from one (source, page)."""
    if limit < 0 or max_per_page < 1:
        raise ValueError("bad limits")
    out: list[str] = []
    per_page: dict[tuple[str, int], int] = {}
    for cid in ranked:
        cand = candidates.get(cid)
        if cand is None:
            continue
        key = (cand.source_id, cand.page)
        if per_page.get(key, 0) >= max_per_page:
            continue
        per_page[key] = per_page.get(key, 0) + 1
        out.append(cid)
        if len(out) >= limit:
            break
    return out


def gate(top: Sequence[Candidate], disease: str | None, min_cosine: float) -> Gate:
    """Spec 10.4 retrieval gate over the final top-k, stricter on the score arm (see module doc)."""
    cosines = [c.cosine for c in top if c.cosine is not None]
    best = max(cosines) if cosines else None
    support = sum(1 for c in top if disease is not None and c.disease == disease)
    on_topic = disease is None or support >= 1
    if on_topic and best is not None and best >= min_cosine:
        return Gate(True, "score", best, support)
    if support >= MIN_DISEASE_SUPPORT:
        return Gate(True, "disease_support", best, support)
    return Gate(False, "kb_gap", best, support)


# -- metrics (golden set) ------------------------------------------------------------------------
def recall_at(ranked: Sequence[str], relevant: Sequence[str], k: int) -> float:
    """|relevant in top-k| / |relevant|. An item with no relevant ids is a caller error."""
    rel = set(relevant)
    if not rel:
        raise ValueError("no relevant ids")
    return len(rel & set(ranked[:k])) / len(rel)


def hit_at(ranked: Sequence[str], relevant: Sequence[str], k: int) -> float:
    """1.0 if any relevant id is in the top-k."""
    if not relevant:
        raise ValueError("no relevant ids")
    return 1.0 if set(relevant) & set(ranked[:k]) else 0.0


def reciprocal_rank(ranked: Sequence[str], relevant: Sequence[str], k: int) -> float:
    """1 / rank of the first relevant id within the top-k, else 0."""
    rel = set(relevant)
    if not rel:
        raise ValueError("no relevant ids")
    for rank, cid in enumerate(ranked[:k], start=1):
        if cid in rel:
            return 1.0 / rank
    return 0.0
