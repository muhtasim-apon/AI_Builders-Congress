"""Voice agent policy (plan.md P3). Pure logic: no DB, network, framework or clock.

The LLM only SUGGESTS (an intent, candidate diseases, a question id). This module decides what the
agent may do next, and is the only place that decides it:
- escalate on risk words (poisoning, chemicals/doses, a whole field) or when a human is asked for;
- at most MAX_CLARIFY follow-up questions per conversation, only from the curated question bank;
- a second "not sure" in a conversation escalates instead of looping;
- everything outside the knowledge base or outside rice is never guessed.
It also scrubs phone numbers, e-mail addresses and self-introduced names from a transcript before it
reaches the LLM (DECISIONS D-043).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

MAX_CLARIFY = 2
MAX_TRANSCRIPT = 1000
ACTIONS = frozenset({"ask", "advise", "not_sure", "escalate", "out_of_scope", "area_alerts"})
INTENTS = frozenset({"describe_problem", "ask_area_alerts", "ask_human", "other"})
HEALTHY = "healthy"
_ID = re.compile(r"^[a-z0-9_]{1,40}$")
_BENGALI = re.compile(r"[ঀ-৿]")


def _norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).lower().split())


# --- risk and human-request words ----------------------------------------------------------------
# Phrases are matched as substrings of the normalised text; TOKENS only as whole words, because
# short words hide inside harmless ones ("বিষ" = poison is inside "বিষয়" = topic).
_RISK_PHRASES: dict[str, tuple[str, ...]] = {
    "health_emergency": (
        "বিষ খেয়ে", "হাসপাতাল", "বমি", "অজ্ঞান", "শ্বাস কষ্ট", "শ্বাসকষ্ট",
        "swallowed", "hospital", "vomit", "unconscious",
    ),
    "chemical_question": (
        "কীটনাশক", "কিটনাশক", "ছত্রাকনাশক", "বালাইনাশক", "আগাছানাশক", "মাত্রা", "কত মিলি", "কত গ্রাম ওষুধ",
        "pesticide", "fungicide", "insecticide", "herbicide", "dose", "dosage",
    ),
    "whole_field": (
        "পুরো জমি", "পুরা জমি", "সারা জমি", "সব জমি", "পুরো ক্ষেত", "পুরা ক্ষেত", "সব গাছ মরে",
        "whole field", "entire field", "all my plants",
    ),
}  # fmt: skip
_RISK_TOKENS: dict[str, frozenset[str]] = {
    "health_emergency": frozenset({"বিষ", "বিষে", "বিষাক্ত", "poison", "poisoned", "poisoning"}),
    "chemical_question": frozenset({"ওষুধ", "ঔষধ", "ওষুদ", "স্প্রে", "spray", "chemical"}),
}
_HUMAN_PHRASES = (
    "মানুষের সাথে", "মানুষের সঙ্গে", "কর্মকর্তা", "অফিসার", "কৃষি অফিস", "কল সেন্টার",
    "talk to a person", "talk to someone", "human", "officer", "call centre", "call center",
)  # fmt: skip
_TOKEN_SPLIT = re.compile(r"[\s,.;:!?।()\"'\-]+")
_RISK_ORDER = ("health_emergency", "chemical_question", "whole_field")
_RISK_NORM = {
    r: (
        tuple(_norm(p) for p in _RISK_PHRASES[r]),
        frozenset(_norm(t) for t in _RISK_TOKENS.get(r, frozenset())),
    )
    for r in _RISK_ORDER
}
_HUMAN_NORM = tuple(_norm(p) for p in _HUMAN_PHRASES)


def _tokens(norm: str) -> set[str]:
    return {t for t in _TOKEN_SPLIT.split(norm) if t}


def risk_reason(transcript: str) -> str | None:
    """First matching risk category, or None. Order matters: health first."""
    norm = _norm(transcript)
    tokens = _tokens(norm)
    for reason in _RISK_ORDER:
        phrases, words = _RISK_NORM[reason]
        if any(p in norm for p in phrases) or tokens & words:
            return reason
    return None


def asks_for_human(transcript: str) -> bool:
    norm = _norm(transcript)
    return any(p in norm for p in _HUMAN_NORM)


# --- scrubbing -----------------------------------------------------------------------------------
_BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
_DIGIT_WORDS = frozenset(
    _norm(w)
    for w in (
        "শূন্য", "শুন্য", "এক", "দুই", "তিন", "চার", "পাঁচ", "ছয়", "সাত", "আট", "নয়",
        "জিরো", "ওয়ান", "টু", "থ্রি", "ফোর", "ফাইভ", "সিক্স", "সেভেন", "এইট", "নাইন",
        "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "oh",
    )
)  # fmt: skip
_PHONE_DIGITS = re.compile(r"\+?\d(?:[\s\-.]*\d){6,}")
_EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
_NAME_INTRO = re.compile(r"(আমার নাম|আমি হলাম|my name is)\s+(\S+)(\s+\S+)?", re.IGNORECASE)
PHONE_MASK = "[ফোন নম্বর]"
EMAIL_MASK = "[ইমেইল]"
NAME_MASK = "[নাম]"
MIN_PHONE_WORDS = 7


def _mask_digit_words(text: str) -> str:
    words = text.split(" ")
    out: list[str] = []
    run: list[str] = []
    for word in [*words, ""]:  # sentinel flushes the last run
        if word and _norm(word).strip(",.।") in _DIGIT_WORDS:
            run.append(word)
            continue
        if len(run) >= MIN_PHONE_WORDS:
            out.append(PHONE_MASK)
        else:
            out.extend(run)
        run = []
        if word:
            out.append(word)
    return " ".join(out)


def scrub(text: str) -> str:
    """Remove phone numbers (digits in Bangla or Latin script, or 7+ spoken digit words), e-mail
    addresses and self-introduced names. Short numbers such as doses ("৫ কেজি") are kept."""
    if not isinstance(text, str):
        return ""
    clean = " ".join(unicodedata.normalize("NFC", text).split())[:MAX_TRANSCRIPT]
    clean = _EMAIL.sub(EMAIL_MASK, clean)
    latin = clean.translate(_BN_DIGITS)  # same length: Bangla digits map 1:1 to Latin digits
    spans = [m.span() for m in _PHONE_DIGITS.finditer(latin)]
    for start, end in reversed(spans):
        clean = clean[:start] + PHONE_MASK + clean[end:]
    clean = _mask_digit_words(clean)
    return _NAME_INTRO.sub(lambda m: f"{m.group(1)} {NAME_MASK}", clean)


# --- question bank -------------------------------------------------------------------------------
@dataclass(frozen=True)
class Option:
    id: str
    disease: str | None  # None = "I don't know"
    text: dict[str, str]


@dataclass(frozen=True)
class Question:
    id: str
    covers: frozenset[str]
    text: dict[str, str]
    options: tuple[Option, ...]

    def option(self, option_id: str) -> Option | None:
        return next((o for o in self.options if o.id == option_id), None)


class BankError(ValueError):
    """The question bank file is malformed (a build-time error, never shown to a farmer)."""


def _texts(raw: Any, where: str) -> dict[str, str]:
    if not isinstance(raw, dict) or not all(isinstance(raw.get(k), str) for k in ("bn", "en")):
        raise BankError(f"{where}: needs bn and en text")
    if not _BENGALI.search(raw["bn"]) or not raw["en"].strip():
        raise BankError(f"{where}: bn must be Bangla and en must not be empty")
    return {"bn": raw["bn"], "en": raw["en"]}


def _option(raw: Any, known: frozenset[str], where: str) -> Option:
    if not isinstance(raw, dict) or not isinstance(raw.get("id"), str) or not _ID.match(raw["id"]):
        raise BankError(f"{where}: bad option id")
    disease = raw.get("disease")
    if disease is not None and disease not in known:
        raise BankError(f"{where}: unknown disease {disease!r}")
    return Option(id=raw["id"], disease=disease, text=_texts(raw.get("text"), where))


def _question(raw: Any, known: frozenset[str]) -> Question:
    if not isinstance(raw, dict) or not isinstance(raw.get("id"), str) or not _ID.match(raw["id"]):
        raise BankError("bad question id")
    qid = raw["id"]
    options_raw = raw.get("options")
    if not isinstance(options_raw, list) or not 2 <= len(options_raw) <= 4:
        raise BankError(f"{qid}: needs 2 to 4 options")
    options = tuple(_option(o, known, qid) for o in options_raw)
    if len({o.id for o in options}) != len(options):
        raise BankError(f"{qid}: duplicate option ids")
    if sum(o.disease is None for o in options) != 1:
        raise BankError(f"{qid}: needs exactly one 'I don't know' option")
    covers = frozenset(o.disease for o in options if o.disease is not None)
    if covers != frozenset(raw.get("covers") or ()):
        raise BankError(f"{qid}: 'covers' must equal the option diseases")
    return Question(id=qid, covers=covers, text=_texts(raw.get("text"), qid), options=options)


def parse_bank(raw: Any, known: frozenset[str]) -> dict[str, Question]:
    """Validate the parsed `clarify_questions.json`. Raises BankError on any defect."""
    if not isinstance(raw, dict) or not isinstance(raw.get("questions"), list):
        raise BankError("missing 'questions' list")
    questions = [_question(q, known) for q in raw["questions"]]
    bank = {q.id: q for q in questions}
    if len(bank) != len(questions):
        raise BankError("duplicate question ids")
    return bank


# --- deciding the next action --------------------------------------------------------------------
@dataclass(frozen=True)
class TurnState:
    transcript: str  # already scrubbed; "" when the turn is a button answer
    intent: str  # one of INTENTS
    candidates: tuple[str, ...]  # diseases the LLM read from the words, KB-validated, best first
    photo_status: str | None  # diagnosed | healthy | not_sure | None (no photo this turn)
    photo_disease: str | None
    photo_band: str | None  # high | medium
    photo_reason: str | None  # decision.REASONS when photo_status == not_sure
    answer: tuple[str, str] | None  # (question_id, option_id) when the farmer tapped/said an option
    asked: tuple[str, ...]  # question ids already asked in this conversation
    not_sure_count: int  # earlier not_sure results in this conversation


@dataclass(frozen=True)
class NextAction:
    action: str  # one of ACTIONS
    reason: str
    disease: str | None = None
    basis: str | None = None  # photo | answer | words (only for advise)
    band: str | None = None  # high | medium (only for advise from a photo)
    question_id: str | None = None


def make_state(  # noqa: PLR0913
    *,
    transcript: str,
    intent: Any,
    candidates: Any,
    known: frozenset[str],
    photo_status: str | None = None,
    photo_disease: str | None = None,
    photo_band: str | None = None,
    photo_reason: str | None = None,
    answer: tuple[str, str] | None = None,
    asked: tuple[str, ...] = (),
    not_sure_count: int = 0,
) -> TurnState:
    """Build a state from untrusted LLM output (sanitised, never raises on it) and trusted counters
    (raises ValueError if they are impossible: that is a bug, not bad input)."""
    if not 0 <= len(asked) <= MAX_CLARIFY or not 0 <= not_sure_count <= 100:
        raise ValueError("impossible conversation counters")
    clean_intent = intent if isinstance(intent, str) and intent in INTENTS else "other"
    picked: list[str] = []
    if isinstance(candidates, list | tuple):
        for c in candidates:
            if isinstance(c, str) and c in known and c not in picked:
                picked.append(c)
    return TurnState(
        transcript=transcript if isinstance(transcript, str) else "",
        intent=clean_intent,
        candidates=tuple(picked[:3]),
        photo_status=photo_status,
        photo_disease=photo_disease,
        photo_band=photo_band,
        photo_reason=photo_reason,
        answer=answer,
        asked=tuple(asked),
        not_sure_count=not_sure_count,
    )


def pick_question(
    diseases: tuple[str, ...], bank: dict[str, Question], asked: tuple[str, ...]
) -> Question | None:
    """A not-yet-asked question that tells the first two candidates apart; with one candidate, any
    not-yet-asked question that covers it. Deterministic (bank order)."""
    if len(asked) >= MAX_CLARIFY or not diseases:
        return None
    fresh = [q for q in bank.values() if q.id not in asked]
    want = set(diseases[:2])
    return next((q for q in fresh if want <= q.covers), None)


def _not_sure(state: TurnState, reason: str) -> NextAction:
    if state.not_sure_count >= 1:
        return NextAction("escalate", "repeated_not_sure")
    return NextAction("not_sure", reason)


def _from_answer(
    state: TurnState, answer: tuple[str, str], bank: dict[str, Question]
) -> NextAction:
    qid, oid = answer
    question = bank.get(qid)
    option = question.option(oid) if question else None
    if question is None or option is None or qid not in state.asked:
        return _not_sure(state, "invalid_answer")
    if option.disease is not None:
        return NextAction("advise", "answer", disease=option.disease, basis="answer")
    # "I don't know": try one more question about the same diseases, otherwise give up honestly
    follow = pick_question(tuple(sorted(question.covers)), bank, state.asked)
    if follow is not None:
        return NextAction("ask", "dont_know", question_id=follow.id)
    return _not_sure(state, "unresolved")


def _from_photo(state: TurnState, bank: dict[str, Question]) -> NextAction | None:
    if state.photo_status == "diagnosed" and state.photo_disease:
        if state.photo_band != "high":
            pair = (state.photo_disease, *[c for c in state.candidates if c != state.photo_disease])
            question = pick_question(pair, bank, state.asked)
            if question is not None:
                return NextAction("ask", "medium_confidence", question_id=question.id)
        return NextAction(
            "advise", "photo", disease=state.photo_disease, basis="photo", band=state.photo_band
        )
    if state.photo_status == HEALTHY:
        if state.candidates:  # the photo looks healthy but the farmer describes symptoms
            return _not_sure(state, "photo_words_conflict")
        return NextAction("advise", "photo", disease=HEALTHY, basis="photo", band=state.photo_band)
    if state.photo_status == "not_sure" and state.photo_reason in ("not_rice", "not_a_plant"):
        return NextAction("out_of_scope", state.photo_reason)
    return None


def next_action(state: TurnState, bank: dict[str, Question]) -> NextAction:  # noqa: PLR0911
    """Decide what the agent does this turn. Never raises on a well-formed state."""
    risk = risk_reason(state.transcript)
    if risk is not None:
        return NextAction("escalate", risk)
    if state.intent == "ask_human" or asks_for_human(state.transcript):
        return NextAction("escalate", "human_requested")
    if state.answer is not None:
        return _from_answer(state, state.answer, bank)
    decided = _from_photo(state, bank)
    if decided is not None:
        return decided
    if state.intent == "ask_area_alerts" and not state.candidates:
        return NextAction("area_alerts", "asked")
    if state.candidates:
        question = pick_question(state.candidates, bank, state.asked)
        if question is not None:
            return NextAction("ask", "words_only", question_id=question.id)
        if len(state.candidates) == 1:
            return NextAction("advise", "words", disease=state.candidates[0], basis="words")
        return _not_sure(state, "ambiguous")
    if state.photo_status == "not_sure":
        return _not_sure(state, state.photo_reason or "photo_unclear")
    return _not_sure(state, "need_more_info")
