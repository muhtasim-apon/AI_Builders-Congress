"""Validator V1-V10 for the `advice_v3` answer (spec 10.8; DECISIONS D-062). Pure logic.

`check()` returns the failed rule codes (empty = valid). The caller retries once with the codes,
then shows the static card. Codes in BLOCKING mean the model wrote something unsafe, not merely
untidy: they are recorded and counted even when the retry succeeds.

Two rules are stricter than the spec:
- P1: while CHEMICALS_ENABLED is False (the banned list is incomplete, D-061) any chemical block or
  product/class word is refused. V4-V6 still hold for the day a person enables chemicals.
- P2: every number in a step must appear in a passage that step cites, not only chemical doses.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection, Mapping
from typing import Any

from app.domain.advice_validator import (
    BLOCKED_TERMS,
    MIN_BANGLA_RATIO,
    bangla_ratio,
    has_contact_or_markup,
    normalise_digits,
    numbers_in,
)

CHEMICALS_ENABLED = False  # only a person may change this, after kb/banned_pesticides.yaml is full
# Names from kb/banned_pesticides.yaml (kb/ is not in the image; a test keeps the two equal).
BANNED_NAMES = ("কার্বোফুরান", "ফুরাডান", "carbofuran", "furadan")

KEYS = frozenset(
    {
        "summary_bn", "steps_bn", "chemical", "safety_bn", "when_to_seek_help_bn",
        "summary_en", "steps_en", "citations",
    }
)  # fmt: skip
CHEMICAL_KEYS = frozenset({"active_ingredient", "dose_text", "citations"})
SUMMARY = (20, 280)
STEP = (5, 160)
HELP = (10, 200)
MAX_STEPS = 6
MAX_SAFETY = 400
MAX_CITATIONS = 8
BLOCKING = frozenset({"V3_unknown_source", "V4_dose", "V5_banned", "P1_chemical_off", "P2_numbers"})

# Fixed wording sent back to the model on the one retry: never the model's or the farmer's text.
FEEDBACK: dict[str, str] = {
    "V1_shape": "the JSON keys, types or lengths were wrong",
    "V2_citations": "a step or the answer had no citation",
    "V3_unknown_source": "a cited id was not one of the given sources",
    "V4_dose": "the dose was not copied exactly from its cited source",
    "V5_banned": "a banned pesticide was named",
    "V6_safety": "the safety line was missing",
    "V7_language": "the Bangla fields were not mostly Bangla script",
    "V8_contact": "a link, phone number, e-mail address or markup was present",
    "V9_disease": "the summary did not name the diagnosed disease",
    "V10_parity": "steps_en and steps_bn had different lengths",
    "P1_chemical_off": "a pesticide or its product name was mentioned; chemical must be null",
    "P2_numbers": "a number was not in the passage cited for that step",
    # codes of the advice_v1/v2 validator
    "V3_numbers": "a number was not in a cited source",
    "V4_chemical": "a pesticide or its product name was mentioned; chemical must be null",
    "V5_language": "the text was not mostly Bangla script",
    "V6_injection": "a link, contact detail or markup was present",
}


def feedback(codes: Collection[str]) -> str:
    """One line per failed rule, from the fixed table only."""
    return "; ".join(FEEDBACK[c] for c in codes if c in FEEDBACK)


def _text(value: Any, bounds: tuple[int, int]) -> bool:
    return isinstance(value, str) and bounds[0] <= len(value.strip()) <= bounds[1]


def _ids(value: Any) -> bool:
    return (
        isinstance(value, list)
        and len(value) <= MAX_CITATIONS
        and all(isinstance(c, str) for c in value)
    )


def _shape_ok(a: Any) -> bool:
    if not isinstance(a, dict) or set(a) != KEYS:
        return False
    steps, chem = a["steps_bn"], a["chemical"]
    return (
        _text(a["summary_bn"], SUMMARY)
        and _text(a["summary_en"], SUMMARY)
        and _text(a["when_to_seek_help_bn"], HELP)
        and (a["safety_bn"] is None or _text(a["safety_bn"], (0, MAX_SAFETY)))
        and _ids(a["citations"])
        and isinstance(steps, list)
        and 1 <= len(steps) <= MAX_STEPS
        and all(
            isinstance(s, dict)
            and set(s) == {"text", "citations"}
            and _text(s["text"], STEP)
            and _ids(s["citations"])
            for s in steps
        )
        and isinstance(a["steps_en"], list)
        and all(_text(s, STEP) for s in a["steps_en"])
        and (
            chem is None
            or (
                isinstance(chem, dict)
                and set(chem) == CHEMICAL_KEYS
                and _text(chem["active_ingredient"], (1, 120))
                and _text(chem["dose_text"], (1, 200))
                and _ids(chem["citations"])
            )
        )
    )


def canonical(text: str) -> str:
    """NFC, one kind of digit, single spaces, lower case: how a dose or a name is compared."""
    return re.sub(r"\s+", " ", normalise_digits(unicodedata.normalize("NFC", text))).strip().lower()


def _names(text: str, terms: Collection[str]) -> bool:
    return any(canonical(term) in text for term in terms)


def _source_errors(a: dict[str, Any], retrieved: Mapping[str, str]) -> list[str]:
    """V2, V3, P2: each step stands on passages that were really retrieved."""
    errors: list[str] = []
    lists = [a["citations"], *(s["citations"] for s in a["steps_bn"])]
    if not all(lists):
        errors.append("V2_citations")
    cited = {c for ids in lists for c in ids}
    if cited - set(retrieved):
        errors.append("V3_unknown_source")

    def numbers(ids: Collection[str]) -> set[str]:
        return {n for c in ids if c in retrieved for n in numbers_in(retrieved[c])}

    step_bad = any(numbers_in(s["text"]) - numbers(s["citations"]) for s in a["steps_bn"])
    other = " ".join([a["summary_bn"], a["summary_en"], a["when_to_seek_help_bn"], *a["steps_en"]])
    if step_bad or numbers_in(other) - numbers(cited):
        errors.append("P2_numbers")
    return errors


def _chemical_errors(
    a: dict[str, Any], retrieved: Mapping[str, str], body: str, *, enabled: bool
) -> list[str]:
    """V4, V5, V6 and P1."""
    errors: list[str] = []
    chem = a["chemical"]
    if chem is not None:
        dose = canonical(chem["dose_text"])
        if not any(dose in canonical(retrieved[c]) for c in chem["citations"] if c in retrieved):
            errors.append("V4_dose")
        body = f"{body} {canonical(chem['active_ingredient'])} {dose}"
        if not (a["safety_bn"] or "").strip():
            errors.append("V6_safety")
    if _names(body, BANNED_NAMES):
        errors.append("V5_banned")
    if not enabled and (chem is not None or _names(body, BLOCKED_TERMS)):
        errors.append("P1_chemical_off")
    return errors


def check(
    advice: Any,
    retrieved: Mapping[str, str],
    disease_names: Collection[str],
    *,
    chemicals_enabled: bool = CHEMICALS_ENABLED,
) -> list[str]:
    """Failed rule codes for one model answer. `retrieved` maps chunk id -> passage text."""
    if not _shape_ok(advice):
        return ["V1_shape"]
    everything = " ".join(
        [
            advice["summary_bn"],
            *(s["text"] for s in advice["steps_bn"]),
            advice["when_to_seek_help_bn"],
            advice["safety_bn"] or "",
            advice["summary_en"], *advice["steps_en"],
        ]
    )  # fmt: skip
    errors = _source_errors(advice, retrieved)
    errors += _chemical_errors(advice, retrieved, canonical(everything), enabled=chemicals_enabled)
    steps = " ".join(s["text"] for s in advice["steps_bn"])
    fields = (advice["summary_bn"], steps, advice["when_to_seek_help_bn"])
    if min(bangla_ratio(f) for f in fields) < MIN_BANGLA_RATIO:
        errors.append("V7_language")
    if has_contact_or_markup(everything):
        errors.append("V8_contact")
    summary = canonical(f"{advice['summary_bn']} {advice['summary_en']}")
    # "ব্লাস্ট রোগ" may be written "ব্লাস্ট"
    stems = [n.removesuffix(" রোগ") for n in disease_names]
    if not _names(summary, stems):
        errors.append("V9_disease")
    if len(advice["steps_en"]) != len(advice["steps_bn"]):
        errors.append("V10_parity")
    return errors


def to_view(advice: Mapping[str, Any], safety: str) -> dict[str, Any]:
    """The stored advice: the shape every screen already reads, plus the v3 extras. The safety
    line is always the fixed one."""
    used = [c for s in advice["steps_bn"] for c in s["citations"]]
    return {
        "summary_bn": advice["summary_bn"],
        "steps_bn": [s["text"] for s in advice["steps_bn"]],
        "chemical": advice["chemical"],
        "safety_bn": safety,
        "citations": list(dict.fromkeys([*advice["citations"], *used])),
        "step_citations": [list(s["citations"]) for s in advice["steps_bn"]],
        "when_to_seek_help_bn": advice["when_to_seek_help_bn"],
        "summary_en": advice["summary_en"],
        "steps_en": list(advice["steps_en"]),
    }
