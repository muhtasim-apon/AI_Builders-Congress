"""Pure text steps of KB ingestion (spec 10.2 steps 2-5; CC-45). No I/O, no clock, no network.

The ingestion service (`app/rag/ingest.py`) does fetching, PDF reading and OCR; everything that
decides *what the text is* lives here so it can be tested exhaustively (100 % branch gate):

  page_status      - Unicode text vs legacy-font garbage vs empty page (-> needs_ocr)
  ocr_status       - OCR confidence threshold (-> needs_manual, page excluded)
  normalise        - NFC, whitespace collapse (`match_form`: + Bangla->ASCII digits, for matching)
  strip_repeated   - drop header/footer lines repeated on >= 50 % of pages
  chunk            - heading-aware chunks of 300..500 tokens with 50-token overlap
  tag_disease      - disease key from the synonyms file, else 'general'
  tag_topic        - topic from fixed keyword rules (team-authored rule of thumb), else 'overview'

Why legacy-font detection: Bijoy/SutonnyMJ PDFs extract as Latin letters. Indexing that text would
put garbage into retrieval and citations, so such pages are never chunked from their text layer.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

MIN_BENGALI_RATIO = 0.5  # spec 10.2: below this, a `bn` page's text layer is not trusted
MIN_OCR_CONFIDENCE = 70.0  # spec 10.2: below this, the page needs a human
MIN_PAGE_LETTERS = 20  # fewer letters than this = no usable text layer
REPEAT_SHARE = 0.5  # spec 10.2: header/footer if on >= 50 % of pages
CHUNK_MIN, CHUNK_MAX, CHUNK_OVERLAP = 300, 500, 50

_BN_DIGITS = str.maketrans("".join(chr(0x09E6 + i) for i in range(10)), "0123456789")
_BENGALI = re.compile(r"[ঀ-৿]")
_LETTER = re.compile(r"[^\W\d_]", re.UNICODE)
_SPACE = re.compile("[ \t\u00a0\u200b]+")
_BLANK_LINES = re.compile(r"\n{3,}")
_PAGE_NUMBER = re.compile("^[\\s\\-\u2013\u2014]*[0-9\u09e6-\u09ef]{1,4}[\\s\\-\u2013\u2014]*$")

# Topic rules: first match wins, in this order. Words are plain Bangla/English terms; this is a
# team-authored rule of thumb (admin can correct tags, spec 10.2 step 5).
TOPIC_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("safety", ("সতর্ক", "নিরাপত্তা", "safety")),
    ("weather", ("আবহাওয়া", "তাপমাত্রা", "আর্দ্রতা", "বৃষ্টি", "weather", "humidity")),
    ("symptom", ("লক্ষণ", "symptom")),
    ("cause", ("কারণ", "জীবাণু", "ছত্রাক", "ব্যাকটেরিয়া", "ভাইরাস", "cause", "pathogen")),
    ("prevention", ("প্রতিরোধ", "প্রতিকার", "prevention")),
    ("cultural", ("সার", "সেচ", "পানি", "চাষ", "বীজতলা", "cultural")),
)
TOPICS = frozenset({t for t, _ in TOPIC_RULES} | {"overview"})


@dataclass(frozen=True)
class Chunk:
    text: str
    page: int
    heading_path: tuple[str, ...]
    tokens: int


# -- page triage -------------------------------------------------------------------------------
def bengali_ratio(text: str) -> float:
    """Share of Bengali-block letters among all letters (0.0 when there are no letters)."""
    letters = _LETTER.findall(text or "")
    if not letters:
        return 0.0
    return sum(1 for ch in letters if _BENGALI.match(ch)) / len(letters)


def page_status(text: str, language: str) -> str:
    """'text' if the text layer can be used, else 'needs_ocr' (no text, or legacy-font Bangla)."""
    if len(_LETTER.findall(text or "")) < MIN_PAGE_LETTERS:
        return "needs_ocr"
    if language == "bn" and bengali_ratio(text) < MIN_BENGALI_RATIO:
        return "needs_ocr"
    return "text"


def ocr_status(confidence: float | None) -> str:
    """'text' when OCR is confident enough; otherwise the page is excluded for manual work."""
    if confidence is None or math.isnan(confidence) or confidence < MIN_OCR_CONFIDENCE:
        return "needs_manual"  # None = OCR unavailable; NaN never passes
    return "text"


# -- normalisation -----------------------------------------------------------------------------
def normalise(text: str) -> str:
    """Display form: NFC, collapsed spaces, at most one blank line, trimmed lines."""
    text = unicodedata.normalize("NFC", text or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = [_SPACE.sub(" ", line).strip() for line in text.split("\n")]
    return _BLANK_LINES.sub("\n\n", "\n".join(lines)).strip()


def match_form(text: str) -> str:
    """Matching form (validator V4, keyword search): normalised, Bangla digits -> ASCII, lower."""
    return _SPACE.sub(" ", normalise(text).replace("\n", " ")).translate(_BN_DIGITS).lower()


def strip_repeated(pages: Sequence[str]) -> list[str]:
    """Remove header/footer lines and bare page numbers. A line is a header/footer when it is on
    at least 2 pages AND on >= 50 % of the pages that have text (empty or excluded pages do not
    count, so a one-text-page document never loses its body)."""
    split = [p.split("\n") for p in pages]
    with_text = sum(1 for p in pages if p.strip())
    counts = Counter(ln for lines in split for ln in {x.strip() for x in lines} if ln)
    repeated = {ln for ln, n in counts.items() if n >= 2 and n / max(with_text, 1) >= REPEAT_SHARE}
    out = []
    for lines in split:
        kept = [ln for ln in lines if ln.strip() not in repeated and not _PAGE_NUMBER.match(ln)]
        out.append("\n".join(kept).strip())
    return out


# -- chunking ----------------------------------------------------------------------------------
def _is_heading(line: str) -> bool:
    s = line.strip()
    return 0 < len(s) <= 80 and (s.endswith(":") or s.startswith("#")) and "।" not in s


def chunk(
    pages: Sequence[str],
    count_tokens: Callable[[str], int],
    *,
    min_tokens: int = CHUNK_MIN,
    max_tokens: int = CHUNK_MAX,
    overlap: int = CHUNK_OVERLAP,
) -> list[Chunk]:
    """Heading-aware chunks. A heading closes the current chunk if it already has `min_tokens`;
    a chunk never exceeds `max_tokens` (a single over-long paragraph is split by sentences, then
    by words); consecutive chunks of one section share about `overlap` tokens of context.
    `count_tokens` is injected (the e5 tokenizer in production, a word count in tests)."""
    if not 0 <= overlap < min_tokens <= max_tokens:
        raise ValueError("need 0 <= overlap < min_tokens <= max_tokens")
    out: list[Chunk] = []
    heading: tuple[str, ...] = ()
    buf: list[str] = []
    buf_page = 1

    def flush(keep_overlap: bool) -> None:
        nonlocal buf
        text = " ".join(buf).strip()
        if text:
            out.append(Chunk(text, buf_page, heading, count_tokens(text)))
        if keep_overlap and text:
            words = text.split()
            tail: list[str] = []
            while words and count_tokens(" ".join([words[-1], *tail])) <= overlap:
                tail.insert(0, words.pop())
            buf = [" ".join(tail)] if tail else []
        else:
            buf = []

    for page_no, page in enumerate(pages, start=1):
        for line in (ln.strip() for ln in page.split("\n")):
            if not line:
                continue
            if _is_heading(line):
                if buf and count_tokens(" ".join(buf)) >= min_tokens:
                    flush(keep_overlap=False)
                heading = (line.lstrip("# ").rstrip(":").strip(),)
                continue
            # pieces leave room for the overlap so it always fits in the next chunk
            for piece in _pieces(line, count_tokens, max_tokens - overlap):
                if not buf:
                    buf_page = page_no
                if buf and count_tokens(" ".join([*buf, piece])) > max_tokens:
                    flush(keep_overlap=True)
                    # tokenizers are not exactly additive: never let the overlap break the cap
                    too_long = buf and count_tokens(" ".join([*buf, piece])) > max_tokens
                    if too_long:  # pragma: no cover
                        buf = []
                    buf_page = page_no
                buf.append(piece)
    flush(keep_overlap=False)
    return out


def _pieces(line: str, count_tokens: Callable[[str], int], max_tokens: int) -> list[str]:
    """Split a line longer than max_tokens: by sentence (। . ? !), then by words."""
    if count_tokens(line) <= max_tokens:
        return [line]
    pieces: list[str] = []
    for sentence in (s for s in re.split(r"(?<=[।.?!])\s+", line) if s):
        if count_tokens(sentence) <= max_tokens:
            pieces.append(sentence)
            continue
        cur: list[str] = []
        for word in sentence.split():
            if cur and count_tokens(" ".join([*cur, word])) > max_tokens:
                pieces.append(" ".join(cur))
                cur = []
            cur.append(word)
        pieces.append(" ".join(cur))  # a non-empty sentence always leaves words here
    return pieces


# -- tagging -----------------------------------------------------------------------------------
def synonym_index(taxonomy: Mapping[str, Mapping[str, Sequence[str]]]) -> dict[str, str]:
    """match_form(synonym) -> disease key, longest names first when matching. Raises ValueError
    when one name maps to two diseases (the tag would be ambiguous)."""
    index: dict[str, str] = {}
    for key, entry in taxonomy.items():
        for field in ("bn", "en", "romanised"):
            for name in entry.get(field, ()) or ():
                norm = match_form(str(name))
                if not norm:
                    continue
                if index.get(norm, key) != key:
                    raise ValueError(f"synonym {name!r} maps to two diseases")
                index[norm] = key
    return index


def tag_disease(
    text: str, index: Mapping[str, str], *, exclude: frozenset[str] = frozenset()
) -> str:
    """The disease named most often in the text (ties -> longest name first), else 'general'.
    `exclude` keeps keys such as 'healthy' from tagging chunks."""
    hay = match_form(text)
    counts: Counter[str] = Counter()
    for name in sorted(index, key=len, reverse=True):
        key = index[name]
        if key in exclude:
            continue
        pattern = r"(?<![\wঀ-৿])" + re.escape(name) + r"(?![\wঀ-৿])"
        hits = len(re.findall(pattern, hay))
        if hits:
            counts[key] += hits
            hay = re.sub(pattern, " ", hay)  # a longer name is not counted again as a shorter one
    if not counts:
        return "general"
    return counts.most_common(1)[0][0]


def tag_topic(text: str, heading_path: Sequence[str] = ()) -> str:
    """Topic from the heading first, then the text; 'overview' when no rule matches."""
    for hay in (" ".join(heading_path), text):
        low = match_form(hay)
        for topic, words in TOPIC_RULES:
            if any(w.lower() in low for w in words):
                return topic
    return "overview"
