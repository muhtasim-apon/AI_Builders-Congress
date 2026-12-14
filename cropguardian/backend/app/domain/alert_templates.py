"""Fixed-template outbreak alert text + its validator (Gantt P8 "alert templates + draft validator";
DECISIONS D-055). Pure logic.

Alert text is never written by a language model: it is one fixed sentence per language, filled only
with the division, the disease name from the knowledge base, the case count, the window in days and
the weather band. `validate_alert_text` re-checks every message before it is stored, so a template
edit that drops the "unverified" label, invents a number or names a chemical fails loudly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.domain.advice_validator import BLOCKED_TERMS

UNVERIFIED_BN = "সম্ভাব্য প্রাদুর্ভাব, যাচাই করা হয়নি"
UNVERIFIED_EN = "Possible outbreak, unverified"
MAX_CHARS = 600
BAND_BN = {"low": "কম", "medium": "মাঝারি", "high": "বেশি", "unknown": "জানা নেই"}
BAND_EN = {"low": "low", "medium": "medium", "high": "high", "unknown": "unknown"}
_BN_DIGITS = str.maketrans("0123456789", "".join(chr(0x09E6 + i) for i in range(10)))
_DIGITS_BACK = str.maketrans("".join(chr(0x09E6 + i) for i in range(10)), "0123456789")
_NUMBER = re.compile("[0-9\u09e6-\u09ef]+")


def bn_digits(value: int) -> str:
    return str(value).translate(_BN_DIGITS)


@dataclass(frozen=True)
class AlertFacts:
    disease_bn: str
    disease_en: str
    division_bn: str
    division_en: str
    case_count: int
    window_days: int
    risk_band: str


def render(facts: AlertFacts) -> tuple[str, str]:
    """(message_bn, message_en) for one draft."""
    if facts.risk_band not in BAND_BN:
        raise ValueError("unknown risk band")
    bn = (
        f"{UNVERIFIED_BN}: গত {bn_digits(facts.window_days)} দিনে {facts.division_bn} বিভাগে "
        f"{bn_digits(facts.case_count)}টি ছবিতে {facts.disease_bn}-এর লক্ষণ দেখা গেছে। "
        "নিজের জমির পাতা ভালো করে দেখুন এবং উপজেলা কৃষি অফিসে যোগাযোগ করুন। "
        f"আবহাওয়াজনিত ঝুঁকি: {BAND_BN[facts.risk_band]}।"
    )
    en = (
        f"{UNVERIFIED_EN}: in the last {facts.window_days} days, {facts.case_count} photos from "
        f"{facts.division_en} division showed signs of {facts.disease_en}. "
        "Check the leaves in your own field and contact your upazila agriculture office. "
        f"Weather risk: {BAND_EN[facts.risk_band]}."
    )
    return bn, en


def validate_alert_text(message: str, facts: AlertFacts, *, lang: str) -> list[str]:
    """Named problems (empty = OK): label, length, numbers, chemicals."""
    problems: list[str] = []
    label = UNVERIFIED_BN if lang == "bn" else UNVERIFIED_EN
    if not message.startswith(label):
        problems.append("unverified_label_missing")
    if len(message) > MAX_CHARS:
        problems.append("too_long")
    allowed = {str(facts.case_count), str(facts.window_days)}
    found = {n.translate(_DIGITS_BACK) for n in _NUMBER.findall(message)}
    if not found <= allowed:
        problems.append("number_not_in_facts")
    lowered = message.lower()
    if any(term.lower() in lowered for term in BLOCKED_TERMS):
        problems.append("chemical_named")
    if re.search(r"https?://|www\.|<", message):
        problems.append("markup_or_link")
    return problems
