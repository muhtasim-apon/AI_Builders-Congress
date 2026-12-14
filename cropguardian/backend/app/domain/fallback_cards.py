"""Fallback cards built from verbatim KB text (spec 10.9; CC-07; DECISIONS D-060). Pure logic.

A card never holds a sentence a model wrote: each step is a phrase copied from a cited chunk, so
it cannot carry an invented number or chemical. `python -m app.rag.cards build` writes every card
to `app/data/fallback_cards.json` so a person can review them; a test keeps that file in sync.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from app.domain.advice_validator import MAX_STEP_CHARS
from app.domain.kb_search import Chunk

MAX_STEPS = 5
OFFICE_STEP = "আপনার উপজেলা কৃষি অফিস বা উপসহকারী কৃষি কর্মকর্তার সাথে যোগাযোগ করুন।"
# (chunk id, phrase that must appear verbatim in it): practices that are not specific to a disease
GENERAL_STEPS = (
    ("fs04-blast-p2-prevention", "সুস্থ বীজ ব্যবহার করা"),
    ("fs03-shb-p1-prevention", "সুষম মাত্রায় সার ব্যবহার করা"),
    ("fs04-blast-p2-prevention", "মাটিতে জৈব সার ব্যবহার করা"),
    ("fs07-bs-p1-management", "সঠিক পানি ব্যবস্থাপনা"),
)
HEALTHY_SUMMARY = (
    "ছবিতে কোনো রোগের লক্ষণ পাওয়া যায়নি। নিয়মিত জমি দেখুন। "
    "নিচের সাধারণ যত্নের ধাপগুলো ব্রি-এর ফ্যাক্ট শীট থেকে হুবহু নেয়া।"
)
GENERAL_SUMMARY = (
    "রোগটি নিশ্চিতভাবে বলা যাচ্ছে না। " "নিচের সাধারণ যত্নের ধাপগুলো ব্রি-এর ফ্যাক্ট শীট থেকে হুবহু নেয়া।"
)


def _card(summary: str, steps: list[str], cites: list[str], safety: str) -> dict[str, Any]:
    return {
        "summary_bn": summary,
        "steps_bn": steps,
        "chemical": None,
        "safety_bn": safety,
        "citations": cites,
    }


def disease_card(
    name_bn: str, chunks: Sequence[Chunk], safety: str, *, from_photo: bool = True
) -> dict[str, Any]:
    """Steps from the disease's cultural/prevention chunks, in the order given.
    `from_photo=False` (voice advice from words or answers only) must not claim a photo."""
    steps: list[str] = []
    cites: list[str] = []
    for chunk in chunks:
        if chunk.topic not in ("cultural", "prevention"):
            continue
        body = chunk.text.split(":", 1)[-1]
        for item in (s.strip(" ।;") for s in re.split(r"[;।]", body)):
            if item and len(item) <= MAX_STEP_CHARS and len(steps) < MAX_STEPS:
                steps.append(item + "।")
        cites.append(chunk.id)
        if len(steps) >= MAX_STEPS:
            break
    quoted = bool(steps)
    if not steps:
        steps = [OFFICE_STEP]
        cites = [chunks[0].id] if chunks else []
    summary = (
        f"{'ছবিটি দেখে' if from_photo else 'আপনার বর্ণনা থেকে'} মনে হচ্ছে এটি " f"{name_bn} হতে পারে।"
    )
    if quoted:  # the "contact the office" step is ours, so never claim BRRI wrote it
        summary += " নিচের ধাপগুলো ব্রি-এর ফ্যাক্ট শীট থেকে হুবহু নেয়া।"
    return _card(summary, steps, cites, safety)


def general_card(summary: str, by_id: Mapping[str, Chunk], safety: str) -> dict[str, Any]:
    """The disease-independent card; ValueError if a phrase is no longer in its source."""
    for cid, phrase in GENERAL_STEPS:
        if cid not in by_id or phrase not in by_id[cid].text:
            raise ValueError(f"general step is not verbatim in {cid}")
    return _card(
        summary,
        [phrase + "।" for _, phrase in GENERAL_STEPS],
        list(dict.fromkeys(cid for cid, _ in GENERAL_STEPS)),
        safety,
    )
