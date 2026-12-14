"""Voice agent policy (phase 13, DECISIONS D-044): what the agent is ALLOWED to do next.

Bounded agent: the language model only suggests (intent, candidate diseases, a question id from the
curated bank); this pure function decides. It never sends anything, never names a dose, and hands
over to a person on risk words, dose questions, a request for a human, non-rice crops, or after two
"not sure" answers. Pure: no DB, network, framework or clock (spec 0.2, check_layers.py).
"""

from __future__ import annotations

import random
import re
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, get_args

Action = Literal["ask", "advise", "not_sure", "escalate", "out_of_scope"]
Intent = Literal["describe_problem", "answer", "ask_human", "off_topic", "not_rice", "unclear"]
Band = Literal["high", "medium", "low"]
EscalationReason = Literal[
    "not_sure_twice", "risk_words", "dose_question", "asks_for_human", "not_rice", "off_topic"
]

CLARIFY_BUDGET = 2  # at most two questions per conversation (database CHECK agrees)
NOT_SURE_LIMIT = 2  # the second "not sure" hands over to a person
MAX_TEXT_CHARS = 500
MAX_PHRASINGS = 4
INTENTS: frozenset[str] = frozenset(get_args(Intent))
_ID = re.compile(r"[a-z0-9_]{1,60}")
_OPTION_ID = re.compile(r"[a-z0-9_.]{1,80}")


class BankError(ValueError):
    """The question bank file is malformed."""


# --- question bank ----------------------------------------------------------------------------
@dataclass(frozen=True)
class Option:
    id: str
    points_to: str | None
    text_bn: str
    text_en: str


@dataclass(frozen=True)
class Question:
    id: str
    for_diseases: tuple[str, ...]
    text_bn: str
    text_en: str
    options: tuple[Option, ...]
    also: tuple[tuple[str, str], ...] = ()  # reviewed rephrasings (bn, en) of the same question

    def option(self, option_id: str) -> Option | None:
        return next((o for o in self.options if o.id == option_id), None)

    def view(self, seed: int | None = None) -> dict[str, Any]:
        """With a seed: one of the reviewed phrasings and the answers in a shuffled order, so the
        same question does not read identically every time. 'I don't know' always stays last."""
        text_bn, text_en = self.text_bn, self.text_en
        options = list(self.options)
        if seed is not None:
            rng = random.Random(seed)  # noqa: S311 - wording variety, not security
            text_bn, text_en = rng.choice(((self.text_bn, self.text_en), *self.also))
            known = [o for o in options if o.points_to is not None]
            rng.shuffle(known)
            options = known + [o for o in options if o.points_to is None]
        return {
            "id": self.id,
            "text_bn": text_bn,
            "text_en": text_en,
            "options": [{"id": o.id, "text_bn": o.text_bn, "text_en": o.text_en} for o in options],
        }


@dataclass(frozen=True)
class QuestionBank:
    version: str
    questions: tuple[Question, ...]
    cues: tuple[tuple[str, tuple[str, ...]], ...] = ()  # (disease, BRRI symptom phrases)

    def get(self, question_id: str | None) -> Question | None:
        return next((q for q in self.questions if q.id == question_id), None)

    @property
    def ids(self) -> frozenset[str]:
        return frozenset(q.id for q in self.questions)


def _text(raw: Mapping[str, Any], key: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > 200:
        raise BankError(f"{key} must be 1-200 characters")
    return value.strip()


def parse_bank(raw: Mapping[str, Any], diseases: frozenset[str]) -> QuestionBank:
    """Validate the curated bank against the knowledge base's disease codes."""
    questions: list[Question] = []
    seen_q: set[str] = set()
    seen_o: set[str] = set()
    for item in raw.get("questions") or []:
        qid = item.get("id")
        if not isinstance(qid, str) or not _ID.fullmatch(qid) or qid in seen_q:
            raise BankError(f"bad or duplicate question id {qid!r}")
        seen_q.add(qid)
        targets = tuple(item.get("for") or ())
        if not targets or any(d not in diseases for d in targets):
            raise BankError(f"{qid}: 'for' must list known diseases")
        options: list[Option] = []
        for opt in item.get("options") or []:
            oid = opt.get("id")
            if not isinstance(oid, str) or not _OPTION_ID.fullmatch(oid) or oid in seen_o:
                raise BankError(f"{qid}: bad or duplicate option id {oid!r}")
            if not oid.startswith(qid + "."):
                raise BankError(f"{qid}: option {oid} must start with the question id")
            seen_o.add(oid)
            points = opt.get("points_to")
            if points is not None and points not in diseases:
                raise BankError(f"{oid}: points_to must be a known disease or null")
            options.append(Option(oid, points, _text(opt, "text_bn"), _text(opt, "text_en")))
        if not 2 <= len(options) <= 4:
            raise BankError(f"{qid}: needs 2-4 options")
        if all(o.points_to is not None for o in options):
            raise BankError(f"{qid}: needs an 'I don't know' option (points_to null)")
        also_raw = item.get("also") or []
        if not isinstance(also_raw, list) or len(also_raw) > MAX_PHRASINGS:
            raise BankError(f"{qid}: 'also' must be a list of at most {MAX_PHRASINGS} phrasings")
        also = tuple((_text(a, "text_bn"), _text(a, "text_en")) for a in also_raw)
        questions.append(
            Question(
                qid, targets, _text(item, "text_bn"), _text(item, "text_en"), tuple(options), also
            )
        )
    if not questions:
        raise BankError("the bank has no questions")
    version = raw.get("version")
    if not isinstance(version, str) or not version:
        raise BankError("version is required")
    return QuestionBank(version, tuple(questions), _parse_cues(raw.get("cues") or {}, diseases))


def _parse_cues(raw: Any, diseases: frozenset[str]) -> tuple[tuple[str, tuple[str, ...]], ...]:
    if not isinstance(raw, Mapping):
        raise BankError("cues must map disease codes to phrase lists")
    cues: list[tuple[str, tuple[str, ...]]] = []
    for disease, phrases in raw.items():
        if disease not in diseases:
            raise BankError(f"cues: unknown disease {disease!r}")
        if not isinstance(phrases, list) or not phrases:
            raise BankError(f"cues: {disease} needs a non-empty phrase list")
        clean: list[str] = []
        for p in phrases:
            if not isinstance(p, str) or not 2 <= len(p.strip()) <= 40:
                raise BankError(f"cues: {disease} phrases must be 2-40 characters")
            clean.append(_fold(p))
        cues.append((disease, tuple(dict.fromkeys(clean))))
    return tuple(cues)


def _fold(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold().strip()


def symptom_candidates(text: str, bank: QuestionBank) -> tuple[str, ...]:
    """Diseases whose BRRI symptom phrases appear in the farmer's words, most matches first (max 3).
    Only narrows which question to ask; never enough on its own to settle a diagnosis."""
    words = _fold(text)
    if not words:
        return ()
    scores = [(sum(p in words for p in phrases), i, d) for i, (d, phrases) in enumerate(bank.cues)]
    ranked = sorted((s for s in scores if s[0] > 0), key=lambda s: (-s[0], s[1]))
    return tuple(d for _, _, d in ranked[:MAX_CANDIDATES])


# --- the model's classification, checked ------------------------------------------------------
@dataclass(frozen=True)
class IntentReply:
    intent: str
    candidates: tuple[str, ...]
    band: str | None
    question_id: str | None


BANDS: frozenset[str] = frozenset(get_args(Band))
MAX_CANDIDATES = 3


def parse_intent(
    data: Mapping[str, Any] | None, diseases: frozenset[str], question_ids: frozenset[str]
) -> IntentReply:
    """Keep only what the model was allowed to say: a known intent, known disease codes (max 3,
    no repeats), a known band and a question id from the curated bank. Anything else is dropped;
    a missing or broken reply becomes 'unclear'."""
    if not isinstance(data, Mapping):
        return IntentReply("unclear", (), None, None)
    intent = data.get("intent")
    raw = data.get("candidates")
    listed = raw if isinstance(raw, list | tuple) else []
    candidates = tuple(dict.fromkeys(c for c in listed if isinstance(c, str) and c in diseases))
    band = data.get("confidence")
    qid = data.get("question_id")
    return IntentReply(
        intent=intent if isinstance(intent, str) and intent in INTENTS else "unclear",
        candidates=candidates[:MAX_CANDIDATES],
        band=band if isinstance(band, str) and band in BANDS else None,
        question_id=qid if isinstance(qid, str) and qid in question_ids else None,
    )


# --- privacy scrub (before anything reaches the language model) -------------------------------
_BN_DIGITS = str.maketrans("".join(chr(0x09E6 + i) for i in range(10)), "0123456789")
_DIGIT = r"[0-9\u09e6-\u09ef]"  # Latin or Bangla digits
_PHONE = re.compile(
    rf"(?<![\w\u09e6-\u09ef])\+?{_DIGIT}(?:[\s\-.]?{_DIGIT}){{6,}}(?![\w\u09e6-\u09ef])"
)
_URL = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_EMAIL = re.compile(r"[\w.!#$%&'*+/=?^`{|}~-]+@[\w-]+(?:\.[\w-]+)+")
_NAME = re.compile(
    r"(আমার নাম|আমি হলাম|my name is|i am called)\s+[^\s,।.!?]+(?:\s+[^\s,।.!?]+)?",
    re.IGNORECASE,
)
_SPACES = re.compile(r"\s+")


# Speech-to-text often writes a dictated number as words ("শূন্য এক সাত ..."). Seven or more digit
# words in a row are treated as a phone number; shorter runs ("দুই তিন দিন") are kept.
_DIGIT_WORDS = frozenset(
    unicodedata.normalize("NFC", w)
    for w in (
        "শূন্য", "শুন্য", "এক", "দুই", "তিন", "চার", "পাঁচ", "ছয়", "সাত", "আট", "নয়",
        "জিরো", "ওয়ান", "টু", "থ্রি", "ফোর", "ফাইভ", "সিক্স", "সেভেন", "এইট", "নাইন",
        "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "oh",
    )
)  # fmt: skip
MIN_PHONE_WORDS = 7


def _mask_digit_words(text: str) -> str:
    out: list[str] = []
    run: list[str] = []
    for word in [*text.split(" "), ""]:  # the empty sentinel flushes the last run
        if word and word.lower().strip(",.।") in _DIGIT_WORDS:
            run.append(word)
            continue
        out.extend(["[ফোন]"] if len(run) >= MIN_PHONE_WORDS else run)
        run = []
        if word:
            out.append(word)
    return " ".join(out)


def scrub(text: str) -> str:
    """Remove phone and ID numbers (7+ Bangla or Latin digits, or 7+ spoken digit words), links,
    e-mail addresses and self-introduced names, collapse whitespace and cap the length. The result
    is what the language model may see. Text is NFC-normalised first so letters always match."""
    cleaned = _SPACES.sub(" ", unicodedata.normalize("NFC", text)).strip()
    cleaned = _URL.sub("[লিংক]", cleaned)
    cleaned = _EMAIL.sub("[ইমেইল]", cleaned)
    cleaned = _PHONE.sub("[ফোন]", cleaned)
    cleaned = _mask_digit_words(cleaned)
    cleaned = _NAME.sub(lambda m: f"{m.group(1)} [নাম]", cleaned)
    return _SPACES.sub(" ", cleaned).strip()[:MAX_TEXT_CHARS]


# --- risk words (code rules; the model's own "needs a human" flag is only a hint) -------------
_RISK: dict[str, tuple[str, ...]] = {
    "health": (
        "বিষ খে", "বিষক্রিয়া", "হাসপাতাল", "মাথা ঘোর", "বমি", "শ্বাসকষ্ট", "চুলকা", "অজ্ঞান",
        "খেয়ে ফেলেছে", "গিলে ফেলেছে", "poison", "hospital", "vomit", "dizzy", "faint", "rash",
        "breathing", "swallowed", "drank",
    ),
    "severe": ("পুরো জমি", "সব জমি", "পুরা জমি", "whole field", "entire field"),
    "dose": (
        "কত মিলি", "কত গ্রাম", "কতটুকু ওষুধ", "কত ওষুধ", "ওষুধের মাত্রা", "মাত্রা কত", "ডোজ",
        "দ্বিগুণ", "তিন গুণ", "তিনগুণ", "dose", "dosage", "how much medicine", "how much spray",
        "how much pesticide",
    ),
    "human": (
        "অফিসারের সাথে", "কর্মকর্তার সাথে", "মানুষের সাথে কথা", "কারো সাথে কথা", "অফিসার চাই",
        "talk to an officer", "talk to a human", "real person", "speak to someone",
    ),
}  # fmt: skip


def risk_flags(text: str) -> frozenset[str]:
    """Which risk groups the farmer's words touch: health, severe, dose, human."""
    lowered = unicodedata.normalize("NFC", text).lower().translate(_BN_DIGITS)
    return frozenset(group for group, words in _RISK.items() if any(w in lowered for w in words))


# --- the decision -----------------------------------------------------------------------------
@dataclass(frozen=True)
class TurnState:
    intent: str = "unclear"
    candidates: tuple[str, ...] = ()  # model's suggestions, most likely first (unchecked)
    band: str | None = None  # model's confidence in the first candidate
    photo_disease: str | None = None  # vision diagnosis of a photo in this conversation
    photo_band: str | None = None  # "high" | "medium" from the scan pipeline
    answer_points_to: str | None = None  # disease the tapped option points to (from the bank)
    suggested_question: str | None = None  # model's pick (accepted only if allowed)
    risks: frozenset[str] = field(default_factory=frozenset)
    clarify_count: int = 0
    not_sure_count: int = 0
    asked: frozenset[str] = field(default_factory=frozenset)
    known_disease: str | None = None  # already settled earlier in this conversation
    seed: int = 0  # from the turn id: breaks ties between equally good questions, replay-stable


@dataclass(frozen=True)
class Decision:
    action: Action
    disease: str | None = None
    question_id: str | None = None
    reason: EscalationReason | None = None


def _known(diseases: frozenset[str], code: str | None) -> str | None:
    return code if code in diseases else None


def _settled(state: TurnState, diseases: frozenset[str]) -> str | None:
    """A disease only counts when the evidence is strong enough; the model alone at 'low' is not."""
    answer = _known(diseases, state.answer_points_to)
    if answer:
        return answer
    photo = _known(diseases, state.photo_disease)
    if photo and state.photo_band == "high":
        return photo
    candidates = [c for c in state.candidates if c in diseases]
    top = candidates[0] if candidates else None
    if photo and state.photo_band == "medium" and photo in candidates[:2]:
        return photo  # photo and words agree
    if top and len(candidates) == 1 and state.band == "high":
        return top
    return _known(diseases, state.known_disease)


def _pick_question(state: TurnState, bank: QuestionBank, diseases: frozenset[str]) -> str | None:
    if state.clarify_count >= CLARIFY_BUDGET:
        return None
    pool = {c for c in state.candidates if c in diseases}
    if state.photo_disease in diseases:
        pool.add(state.photo_disease)
    open_qs = [q for q in bank.questions if q.id not in state.asked]
    suggested = bank.get(state.suggested_question)
    if suggested and suggested in open_qs and (not pool or pool & set(suggested.for_diseases)):
        return suggested.id
    if pool:
        open_qs = [q for q in open_qs if pool & set(q.for_diseases)]
    if not open_qs:
        return None

    def score(q: Question) -> tuple[int, float]:
        # most suspected diseases separated first, then the most focused question
        hits = len(pool & set(q.for_diseases))
        return hits, hits / len(q.for_diseases)

    best = max(score(q) for q in open_qs)
    ties = [q for q in open_qs if score(q) == best]
    return random.Random(state.seed).choice(ties).id  # noqa: S311 - not security


_GUARDS: tuple[tuple[Callable[[TurnState], bool], Decision], ...] = (
    (lambda s: bool({"health", "severe"} & s.risks), Decision("escalate", reason="risk_words")),
    (lambda s: "dose" in s.risks, Decision("escalate", reason="dose_question")),
    (
        lambda s: "human" in s.risks or s.intent == "ask_human",
        Decision("escalate", reason="asks_for_human"),
    ),
    (lambda s: s.intent == "not_rice", Decision("escalate", reason="not_rice")),
    (lambda s: s.intent == "off_topic", Decision("out_of_scope", reason="off_topic")),
)


def next_action(state: TurnState, bank: QuestionBank, diseases: frozenset[str]) -> Decision:
    """ask | advise | not_sure | escalate | out_of_scope, by fixed rules in this order:
    risk and human requests first, then scope, then evidence, then at most two questions."""
    for applies, decision in _GUARDS:
        if applies(state):
            return decision
    disease = _settled(state, diseases)
    if disease:
        return Decision("advise", disease=disease)
    question = _pick_question(state, bank, diseases)
    if question:  # also after "I don't know": the other question may still settle it
        return Decision("ask", question_id=question)
    if state.not_sure_count + 1 >= NOT_SURE_LIMIT:
        return Decision("escalate", reason="not_sure_twice")
    return Decision("not_sure")
