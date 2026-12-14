"""KB ingestion service (spec 10.2; CC-45; spec 16.21 row 5 limits + parser timeout).

18 Oct exit check: extraction on Unicode vs legacy-font fixtures. Fixture PDFs are built in memory
by tests/kb_pdf_factory.py (no third-party document or font in the repo).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import pytest

from app.rag import ingest
from tests import kb_pdf_factory as pdfs

KB = Path(__file__).resolve().parents[3] / "kb"
BN_LINES = ["ধানের পাতায় ছোট ছোট বাদামি দাগ দেখা যায়।", "আক্রান্ত পাতা শুকিয়ে যায়।"]
LEGACY_LINES = ["avbi cvZvq †QvU †QvU ev`vwg `vM †`Lv hvq|", "AvµvšÍ cvZv ïwK‡q hvq|"]


@pytest.fixture(scope="module")
def index():
    return ingest.load_index(KB)


def _ocr(text: str, confidence: float):
    calls = []

    def fake(image):
        calls.append(image.size)
        return (text, confidence)

    fake.calls = calls  # type: ignore[attr-defined]
    return fake


# -- exit check: Unicode vs legacy font -------------------------------------------------------------
def test_unicode_bangla_text_layer_is_extracted_as_is():
    pages = ingest.extract_pages(pdfs.unicode_pdf([BN_LINES]), "bn", ocr=None)
    assert pages == [ingest.ExtractedPage(1, "\n".join(BN_LINES), "text", "text_layer")]


def test_legacy_font_page_is_not_indexed_without_ocr():
    pages = ingest.extract_pages(pdfs.legacy_pdf([LEGACY_LINES]), "bn", ocr=None)
    assert pages == [ingest.ExtractedPage(1, "", "needs_manual", "none")]


def test_legacy_font_page_is_ocrd_at_300_dpi_and_kept_when_confident():
    fake = _ocr("\n".join(BN_LINES), 91.0)
    pages = ingest.extract_pages(pdfs.legacy_pdf([LEGACY_LINES]), "bn", ocr=fake)
    assert pages[0].status == "text" and pages[0].method == "ocr"
    assert pages[0].text.startswith("ধানের") and pages[0].ocr_confidence == 91.0
    assert fake.calls[0][0] == 2550 and fake.calls[0][1] in (3300, 3301)  # letter @ 300 DPI


def test_low_confidence_ocr_page_is_excluded():
    fake = _ocr("\n".join(BN_LINES), 64.0)
    page = ingest.extract_pages(pdfs.legacy_pdf([LEGACY_LINES]), "bn", ocr=fake)[0]
    assert (page.status, page.method, page.text) == ("needs_manual", "ocr", "")


def test_confident_ocr_that_still_reads_as_garbage_is_excluded():
    page = ingest.extract_pages(
        pdfs.legacy_pdf([LEGACY_LINES]), "bn", ocr=_ocr("\n".join(LEGACY_LINES), 95.0)
    )[0]
    assert page.status == "needs_manual"


def test_image_only_page_goes_to_ocr_and_mixed_document_keeps_page_numbers():
    fake = _ocr("", 0.0)
    pages = ingest.extract_pages(pdfs.unicode_pdf([BN_LINES, [], BN_LINES]), "bn", ocr=fake)
    assert [(p.page, p.status) for p in pages] == [(1, "text"), (2, "needs_manual"), (3, "text")]
    assert len(fake.calls) == 1


def test_english_document_legacy_rule_does_not_apply():
    text = "Rice blast lesions are spindle shaped with grey centres."
    pages = ingest.extract_pages(pdfs.legacy_pdf([[text]]), "en", ocr=None)
    assert pages[0].status == "text"


# -- limits (spec 16.21 row 5) ----------------------------------------------------------------------
def test_not_a_pdf_and_too_large_are_refused():
    with pytest.raises(ingest.IngestError) as exc:
        ingest.extract_pages(b"<html>not a pdf</html>", "bn", ocr=None)
    assert exc.value.code == "not_a_pdf"
    with pytest.raises(ingest.IngestError) as exc:
        ingest.check_bytes(b"%PDF-" + b"0" * ingest.MAX_BYTES)
    assert exc.value.code == "pdf_too_large"


def test_too_many_pages_refused(monkeypatch):
    monkeypatch.setattr(ingest, "MAX_PAGES", 2)
    with pytest.raises(ingest.IngestError) as exc:
        ingest.extract_pages(pdfs.unicode_pdf([BN_LINES] * 3), "bn", ocr=None)
    assert exc.value.code == "pdf_too_many_pages"


def test_encrypted_pdf_refused(monkeypatch):
    import pdfplumber

    class Fake:
        doc = SimpleNamespace(encryption=("v4", {}))
        pages: ClassVar[list] = []

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(pdfplumber, "open", lambda *_a, **_k: Fake())
    with pytest.raises(ingest.IngestError) as exc:
        ingest.extract_pages(pdfs.unicode_pdf([BN_LINES]), "bn", ocr=None)
    assert exc.value.code == "pdf_encrypted"


@pytest.mark.parametrize("data", [b"%PDF-1.7\ngarbage", b"%PDF-" + bytes(range(256)) * 4])
def test_broken_pdf_is_unreadable_without_leaking_parser_errors(data):
    with pytest.raises(ingest.IngestError) as exc:
        ingest.extract_pages(data, "bn", ocr=None)
    assert exc.value.code == "pdf_unreadable"


# -- parser isolation: timeout and crash --------------------------------------------------------------
def _sleepy(conn, seconds):
    time.sleep(seconds)


def _crash(conn):
    os._exit(3)


def _answer(conn, kind, value):
    conn.send((kind, value))
    conn.close()


def test_parser_is_killed_after_the_timeout():
    start = time.monotonic()
    with pytest.raises(ingest.IngestError) as exc:
        ingest.run_isolated(_sleepy, 30, timeout=1.0)
    assert exc.value.code == "parse_timeout"
    assert time.monotonic() - start < 15


def test_parser_crash_is_reported_not_hung():
    with pytest.raises(ingest.IngestError) as exc:
        ingest.run_isolated(_crash, timeout=20)
    assert exc.value.code == "parse_crashed"


def test_child_error_code_is_passed_through():
    with pytest.raises(ingest.IngestError) as exc:
        ingest.run_isolated(_answer, "err", "pdf_encrypted", timeout=20)
    assert exc.value.code == "pdf_encrypted"
    assert ingest.run_isolated(_answer, "ok", [1, 2], timeout=20) == [1, 2]


class _Conn:
    def __init__(self):
        self.sent = []

    def send(self, item):
        self.sent.append(item)

    def close(self):
        pass


def test_child_entry_reports_codes_only(monkeypatch):
    conn = _Conn()
    ingest._extract_child(conn, b"nope", "bn", False)
    assert conn.sent == [("err", "not_a_pdf")]

    def boom(*_a):
        raise RuntimeError("secret parser detail")

    monkeypatch.setattr(ingest, "extract_pages", boom)
    conn = _Conn()
    ingest._extract_child(conn, b"%PDF-", "bn", True)
    assert conn.sent == [("err", "pdf_unreadable")]


def test_child_entry_sends_pages():
    conn = _Conn()
    ingest._extract_child(conn, pdfs.unicode_pdf([BN_LINES]), "bn", False)
    assert conn.sent[0][0] == "ok" and conn.sent[0][1][0].status == "text"


# -- tesseract adapter ------------------------------------------------------------------------------
def _tess_data(words, confs):
    n = len(words)
    return {"text": words, "conf": confs, "block_num": [1] * n, "par_num": [1] * n,
            "line_num": list(range(1, n + 1))}  # fmt: skip


def test_tesseract_adapter_joins_words_and_averages_confidence(monkeypatch):
    import pytesseract

    data = _tess_data(["ধান", "", "পাতা", "x"], [90, -1, 80, -1])
    monkeypatch.setattr(pytesseract, "image_to_data", lambda *a, **k: data)
    assert ingest.tesseract_ocr(object()) == ("ধান\nপাতা", 85.0)


def test_tesseract_adapter_empty_page(monkeypatch):
    import pytesseract

    monkeypatch.setattr(pytesseract, "image_to_data", lambda *a, **k: _tess_data([""], [-1]))
    assert ingest.tesseract_ocr(object()) == ("", 0.0)


@pytest.mark.parametrize("error", ["missing", "tess", "timeout"])
def test_tesseract_unavailable_means_none(monkeypatch, error):
    import pytesseract

    exc = {
        "missing": pytesseract.TesseractNotFoundError(),
        "tess": pytesseract.TesseractError(1, "no ben.traineddata"),
        "timeout": RuntimeError("Tesseract process timeout"),
    }[error]

    def raise_(*_a, **_k):
        raise exc

    monkeypatch.setattr(pytesseract, "image_to_data", raise_)
    assert ingest.tesseract_ocr(object()) is None


def test_tesseract_module_missing_means_none(monkeypatch):
    import builtins

    real = builtins.__import__

    def fake_import(name, *a, **k):
        if name == "pytesseract":
            raise ImportError(name)
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    assert ingest.tesseract_ocr(object()) is None


# -- chunk records ----------------------------------------------------------------------------------
DOC = {"id": "brri_fs07_badami_dag", "language": "bn (ASSUMED ...)", "disease_hint": "badami dag",
       "disease_hint_verified": True}  # fmt: skip


def test_build_chunks_tags_ids_and_excludes_manual_pages(index):
    pages = [
        ingest.ExtractedPage(1, "লক্ষণ:\n" + " ".join(BN_LINES * 6), "text", "text_layer"),
        ingest.ExtractedPage(2, "", "needs_manual", "none"),
        ingest.ExtractedPage(3, "প্রতিকার:\nপটাশ সার দিন। খোলপোড়া রোগ হলে...", "text", "ocr", 88.0),
    ]
    records = ingest.build_chunks(DOC, pages, index, count_tokens=len)  # chars as tokens: 300+
    assert [r["id"] for r in records] == [
        "brri-fs07-badami-dag-p1-01",
        "brri-fs07-badami-dag-p3-01",
    ]
    first, second = records
    assert first["disease"] == "brown_spot"  # names no disease -> the verified factsheet hint
    assert first["topic"] == "symptom" and first["heading_path"] == ["লক্ষণ"]
    assert second["disease"] == "sheath_blight"  # the text names another disease
    assert second["method"] == "ocr" and second["language"] == "bn"
    assert all(r["text"] and r["context"] == "" for r in records)


def test_unverified_hint_gives_general(index):
    doc = {**DOC, "disease_hint_verified": False}
    page = ingest.ExtractedPage(1, "সুষম মাত্রায় সার দিন।", "text", "text_layer")
    assert ingest.build_chunks(doc, [page], index)[0]["disease"] == "general"


def test_chunk_ids_are_valid_and_stable_for_long_pages(index):
    long_page = " ".join(["ধানের পাতায় দাগ।"] * 400)
    page = ingest.ExtractedPage(1, long_page, "text", "text_layer")
    a = ingest.build_chunks(DOC, [page], index)
    b = ingest.build_chunks(DOC, [page], index)
    assert a == b and len(a) > 1
    assert all(r["tokens"] <= 500 for r in a)
    assert len({r["id"] for r in a}) == len(a)


def test_doc_language():
    assert ingest.doc_language({"language": "en"}) == "en"
    assert ingest.doc_language({"language": "bn (ASSUMED from file name)"}) == "bn"
    assert ingest.doc_language({"language": "bn/en"}) == "bn"  # stricter rule when unsure
    assert ingest.doc_language({}) == "bn"


# -- manual transcription import --------------------------------------------------------------------
def test_manual_import_keeps_text_byte_identical(index):
    kb = json.loads(ingest.MANUAL_FILE.read_text(encoding="utf-8"))
    records = ingest.import_manual(kb, index)
    assert len(records) == len(kb["chunks"]) == 39
    for rec, src in zip(records, kb["chunks"], strict=True):
        assert rec["text"] == src["text"] and rec["context"] == src.get("context", "")
        assert rec["method"] == "manual_transcription"
    assert {r["topic"] for r in records} <= ingest.kt.TOPICS
    assert "conditions" not in {r["topic"] for r in records}


@pytest.mark.parametrize(
    ("patch", "code"),
    [({"disease": "narrow_brown_spot"}, "unknown_disease"),
     ({"topic": "chemistry"}, "unknown_topic")],
)  # fmt: skip
def test_manual_import_refuses_unknown_labels(index, patch, code):
    kb = {"chunks": [{"id": "a-1", "source_id": "s", "page": 1, "disease": "tungro",
                      "topic": "symptom", "text": "টুংরো", **patch}]}  # fmt: skip
    with pytest.raises(ingest.IngestError) as exc:
        ingest.import_manual(kb, index)
    assert exc.value.code == code


def test_manual_import_refuses_duplicate_ids(index):
    item = {"id": "a-1", "source_id": "s", "page": 1, "disease": "tungro", "topic": "symptom",
            "text": "টুংরো"}  # fmt: skip
    with pytest.raises(ingest.IngestError) as exc:
        ingest.import_manual({"chunks": [item, item]}, index)
    assert exc.value.code == "duplicate_chunk_id"


# -- commands (end to end on fixtures) ------------------------------------------------------------
SOURCE = """documents:
  - id: fixture_doc
    title: "Fixture"
    publisher: "Test"
    url: "https://knowledgebank-brri.org/fixture.pdf"
    edition_date: "2012"
    language: "{lang}"
    licence_note: "test fixture"
    retrieved_at: "2026-12-14"
    sha256: "{sha}"
    bytes: {size}
    extraction: "text"
    status: "{status}"
    disease_hint: "tungro"
    disease_hint_verified: true
"""


@pytest.fixture
def kb_dir(tmp_path):
    shutil.copy(KB / "taxonomy_synonyms.yaml", tmp_path / "taxonomy_synonyms.yaml")
    (tmp_path / "raw").mkdir()
    return tmp_path


def _register(kb_dir, data, *, status="downloaded", sha=None, lang="bn"):
    sha = sha or hashlib.sha256(data).hexdigest()
    text = SOURCE.format(lang=lang, sha=sha, size=len(data), status=status)
    if status != "downloaded":
        text = text.replace(f'    sha256: "{sha}"\n', "")
    (kb_dir / "sources.yaml").write_text(text, encoding="utf-8")
    (kb_dir / "raw" / "fixture_doc.pdf").write_bytes(data)


def test_add_end_to_end_on_a_unicode_fixture(kb_dir, tmp_path):
    data = pdfs.unicode_pdf([BN_LINES, []])
    _register(kb_dir, data)
    out = tmp_path / "out"
    summary = ingest.cmd_add("fixture_doc", use_ocr=False, kb_dir=kb_dir, out_dir=out)
    assert summary["chunks"] == 1 and summary["needs_manual"] == [2]
    records = json.loads((out / "fixture_doc.chunks.json").read_text(encoding="utf-8"))
    assert records[0]["disease"] == "brown_spot"  # the text names it; beats the "tungro" hint
    assert "বাদামি" in records[0]["text"]
    assert ingest.cmd_status(out)["fixture_doc"]["chunks"] == 1


def test_add_legacy_fixture_without_ocr_produces_no_chunks(kb_dir, tmp_path):
    data = pdfs.legacy_pdf([LEGACY_LINES])
    _register(kb_dir, data)
    summary = ingest.cmd_add("fixture_doc", use_ocr=False, kb_dir=kb_dir, out_dir=tmp_path / "o")
    assert summary["chunks"] == 0 and summary["needs_manual"] == [1]  # never garbage chunks


@pytest.mark.parametrize(
    ("setup", "code"),
    [("unknown", "unknown_source"), ("candidate", "source_not_downloaded"),
     ("missing", "raw_file_missing"), ("sha", "sha256_mismatch"), ("big", "pdf_too_large")],
)  # fmt: skip
def test_add_refusals(kb_dir, tmp_path, monkeypatch, setup, code):
    data = pdfs.unicode_pdf([BN_LINES])
    if setup == "candidate":
        _register(kb_dir, data, status="candidate_not_downloaded")
    elif setup == "sha":
        _register(kb_dir, data, sha="0" * 64)
    else:
        _register(kb_dir, data)
    if setup == "missing":
        (kb_dir / "raw" / "fixture_doc.pdf").unlink()
    if setup == "big":
        monkeypatch.setattr(ingest, "MAX_BYTES", 10)
    source = "nope" if setup == "unknown" else "fixture_doc"
    with pytest.raises(ingest.IngestError) as exc:
        ingest.cmd_add(source, use_ocr=False, kb_dir=kb_dir, out_dir=tmp_path / "o")
    assert exc.value.code == code


def test_manual_command_writes_output_and_status(tmp_path):
    out = tmp_path / "out"
    summary = ingest.cmd_manual(kb_dir=KB, out_dir=out)
    assert summary["chunks"] == 39 and summary["pages"] == {}
    assert ingest.cmd_status(out)["manual_transcription"]["sha256"] == summary["sha256"]
    assert ingest.cmd_status(tmp_path / "empty") == {}


def test_cli_prints_summaries_and_returns_2_on_refusal(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(ingest, "OUT_DIR", tmp_path)
    monkeypatch.setattr(
        ingest, "cmd_manual", lambda file: ingest.write_output("m", [], [], tmp_path)
    )
    assert ingest.main(["manual"]) == 0
    assert '"chunks": 0' in capsys.readouterr().out
    assert ingest.main(["status"]) == 0
    assert ingest.main(["add", "no_such_source", "--no-ocr"]) == 2
    err = capsys.readouterr().err
    assert "unknown_source" in err
