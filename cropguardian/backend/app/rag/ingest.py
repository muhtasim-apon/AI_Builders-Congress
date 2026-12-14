"""KB ingestion: PDF -> checked pages -> chunks (spec 10.2 steps 1-5; CC-45; spec 16.21 row 5).

    python -m app.rag.ingest add <source_id> [--file PATH] [--no-ocr]
    python -m app.rag.ingest manual [--file PATH]     # the reviewed transcription (D-033)
    python -m app.rag.ingest fetch <source_id>        # registered source -> kb/raw
    python -m app.rag.ingest status
    python -m app.rag.ingest load [--no-embed]        # into Postgres (DATABASE_URL, system ctx)

Operator-only CLI (no HTTP route yet; the admin KB API arrives on 22 Oct and wraps this module).
Output: `kb/processed/<source_id>.chunks.json` + `kb/processed/manifest.json` (gitignored: the
sources are attribution-only, so the repo never stores their full text beyond D-033's file).

Safety decisions:
- Inputs are pinned: the file's SHA-256 must equal `kb/sources.yaml`; anything else is refused.
- PDF limits: <= 20 MB, <= 50 pages, `%PDF-` magic, encrypted PDFs refused. Parsing runs in a
  child process that is killed after 60 s, so a hostile PDF cannot hang the operator's process.
- A page whose text layer is empty or legacy-font garbage is never chunked from that layer; it is
  OCR'd (Tesseract `ben`, 300 DPI) and kept only if OCR is confident AND the result reads as
  Bangla. Otherwise the page is `needs_manual` and excluded (listed in the output).
- Nothing in a PDF is executed or followed (no links, no embedded files); only text is read.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import multiprocessing as mp
import sys
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.domain import kb_text as kt
from app.rag import sources as kb_sources

MAX_BYTES = 20 * 1024 * 1024
MAX_PAGES = 50
PARSE_TIMEOUT_S = 60.0
OCR_DPI = 300
OCR_TIMEOUT_S = 30
TOPIC_ALIASES = {"conditions": "weather"}  # D-033 topic name -> spec 10.2 topic

KB_DIR = Path(__file__).resolve().parents[3] / "kb"
RAW_DIR = KB_DIR / "raw"
OUT_DIR = KB_DIR / "processed"
MANUAL_FILE = Path(__file__).resolve().parents[1] / "data" / "kb_brri_rice.json"

OcrResult = tuple[str, float] | None  # None = OCR not available
OcrFn = Callable[[Any], OcrResult]


class IngestError(ValueError):
    """Refused input. `code` is stable and safe to show; the message never contains PDF text."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


@dataclass(frozen=True)
class ExtractedPage:
    page: int
    text: str
    status: str  # text | needs_manual
    method: str  # text_layer | ocr | none
    ocr_confidence: float | None = None


# -- limits and extraction -----------------------------------------------------------------------
def check_bytes(data: bytes) -> None:
    if len(data) > MAX_BYTES:
        raise IngestError("pdf_too_large", f"{len(data)} bytes > {MAX_BYTES}")
    if not data.startswith(b"%PDF-"):
        raise IngestError("not_a_pdf")


def doc_language(doc: Mapping[str, Any]) -> str:
    """'en' only when the registry says so plainly; anything else is judged as Bangla (stricter:
    the legacy-font check then applies)."""
    first = str(doc.get("language", "")).strip().split(" ")[0].lower()
    return "en" if first == "en" else "bn"


def extract_pages(data: bytes, language: str, ocr: OcrFn | None) -> list[ExtractedPage]:
    """Per-page text with the legacy-font / OCR rules applied. Raises IngestError only: any
    parser exception from a hostile PDF becomes `pdf_unreadable` (its type name, no text)."""
    check_bytes(data)
    try:
        return _extract(data, language, ocr)
    except IngestError:
        raise
    except Exception as exc:  # pdfminer raises many types for hostile input
        raise IngestError("pdf_unreadable", type(exc).__name__) from exc


def _extract(data: bytes, language: str, ocr: OcrFn | None) -> list[ExtractedPage]:
    import io

    import pdfplumber

    with pdfplumber.open(io.BytesIO(data)) as pdf:
        if getattr(pdf.doc, "encryption", None):
            raise IngestError("pdf_encrypted")
        if not pdf.pages:  # a damaged page tree must not count as "ingested, nothing found"
            raise IngestError("pdf_no_pages")
        if len(pdf.pages) > MAX_PAGES:
            raise IngestError("pdf_too_many_pages", f"{len(pdf.pages)} > {MAX_PAGES}")
        out: list[ExtractedPage] = []
        for number, page in enumerate(pdf.pages, start=1):
            text = page.extract_text() or ""
            if kt.page_status(text, language) == "text":
                out.append(ExtractedPage(number, text, "text", "text_layer"))
                continue
            result = ocr(page.to_image(resolution=OCR_DPI).original) if ocr else None
            out.append(_ocr_page(number, result, language))
    return out


def _ocr_page(number: int, result: OcrResult, language: str) -> ExtractedPage:
    if result is None:
        return ExtractedPage(number, "", "needs_manual", "none")
    text, confidence = result
    if kt.ocr_status(confidence) == "text" and kt.page_status(text, language) == "text":
        return ExtractedPage(number, text, "text", "ocr", confidence)
    return ExtractedPage(number, "", "needs_manual", "ocr", confidence)


def tesseract_ocr(image: Any) -> OcrResult:
    """Tesseract `ben` on one page image: (text, mean word confidence), or None if Tesseract or
    its Bangla data is missing or it times out (the page then needs a human)."""
    try:
        import pytesseract
    except ImportError:
        return None
    try:
        data = pytesseract.image_to_data(
            image, lang="ben", output_type=pytesseract.Output.DICT, timeout=OCR_TIMEOUT_S
        )
    except (pytesseract.TesseractNotFoundError, pytesseract.TesseractError, RuntimeError, OSError):
        return None
    lines: dict[tuple[int, int, int], list[str]] = {}
    confidences: list[float] = []
    for word, conf, block, par, line in zip(
        data["text"], data["conf"], data["block_num"], data["par_num"], data["line_num"],
        strict=True,
    ):  # fmt: skip
        if not str(word).strip() or float(conf) < 0:
            continue
        lines.setdefault((block, par, line), []).append(str(word))
        confidences.append(float(conf))
    if not confidences:
        return ("", 0.0)
    text = "\n".join(" ".join(words) for _, words in sorted(lines.items()))
    return (text, sum(confidences) / len(confidences))


def _extract_child(conn: Any, data: bytes, language: str, use_ocr: bool) -> None:
    """Child-process entry: send ('ok', pages) or ('err', code). Never sends exception text."""
    try:
        pages = extract_pages(data, language, tesseract_ocr if use_ocr else None)
        conn.send(("ok", pages))
    except IngestError as exc:
        conn.send(("err", exc.code))
    except Exception:
        conn.send(("err", "pdf_unreadable"))
    finally:
        conn.close()


def run_isolated(target: Callable[..., None], *args: Any, timeout: float = PARSE_TIMEOUT_S) -> Any:
    """Run `target(conn, *args)` in a spawned child; kill it after `timeout` seconds."""
    ctx = mp.get_context("spawn")
    parent, child = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=target, args=(child, *args), daemon=True)
    proc.start()
    child.close()
    try:
        if not parent.poll(timeout):
            raise IngestError("parse_timeout", f"> {timeout:g} s")
        try:
            kind, value = parent.recv()
        except EOFError as exc:  # child died without answering (e.g. killed by the OS)
            raise IngestError("parse_crashed") from exc
    finally:
        if proc.is_alive():
            proc.terminate()
        proc.join(5)
        parent.close()
    if kind != "ok":
        raise IngestError(str(value))
    return value


# -- chunk records -------------------------------------------------------------------------------
def word_tokens(text: str) -> int:
    """Stand-in token count (whitespace words) until the e5 tokenizer lands (19 Oct plan)."""
    return len(text.split())


def chunk_id(source_id: str, page: int, n: int) -> str:
    return f"{source_id.replace('_', '-')}-p{page}-{n:02d}"


def build_chunks(
    doc: Mapping[str, Any],
    pages: Sequence[ExtractedPage],
    index: Mapping[str, str],
    count_tokens: Callable[[str], int] = word_tokens,
) -> list[dict[str, Any]]:
    usable = [p.text if p.status == "text" else "" for p in pages]
    cleaned = [kt.normalise(t) for t in kt.strip_repeated(usable)]
    hint = index.get(kt.match_form(str(doc.get("disease_hint") or "")))
    fallback = hint if doc.get("disease_hint_verified") is True and hint else "general"
    method = {p.page: p.method for p in pages}
    per_page: Counter[int] = Counter()
    records = []
    for c in kt.chunk(cleaned, count_tokens):
        per_page[c.page] += 1
        disease = kt.tag_disease(c.text, index, exclude=frozenset({"healthy"}))
        records.append(
            {
                "id": chunk_id(str(doc["id"]), c.page, per_page[c.page]),
                "source_id": str(doc["id"]),
                "page": c.page,
                "heading_path": list(c.heading_path),
                "disease": fallback if disease == "general" else disease,
                "topic": kt.tag_topic(c.text, c.heading_path),
                "text": c.text,
                "context": "",
                "tokens": c.tokens,
                "language": doc_language(doc),
                "method": method.get(c.page, "none"),
            }
        )
    return records


def import_manual(
    kb: Mapping[str, Any],
    index: Mapping[str, str],
    count_tokens: Callable[[str], int] = word_tokens,
) -> list[dict[str, Any]]:
    """The D-033 transcription as chunk records. Text and context are kept byte-identical."""
    diseases = set(index.values())
    records = []
    for item in kb["chunks"]:
        if item["disease"] not in diseases:
            raise IngestError("unknown_disease", str(item["disease"]))
        topic = TOPIC_ALIASES.get(item["topic"], item["topic"])
        if topic not in kt.TOPICS:
            raise IngestError("unknown_topic", str(item["topic"]))
        records.append(
            {
                "id": item["id"],
                "source_id": item["source_id"],
                "page": int(item["page"]),
                "heading_path": [],
                "disease": item["disease"],
                "topic": topic,
                "text": item["text"],
                "context": item.get("context", ""),
                "tokens": count_tokens(item["text"]),
                "language": "bn",
                "method": "manual_transcription",
            }
        )
    if len({r["id"] for r in records}) != len(records):
        raise IngestError("duplicate_chunk_id")
    return records


def write_output(
    name: str, records: list[dict[str, Any]], pages: Sequence[ExtractedPage], out_dir: Path
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    body = json.dumps(records, ensure_ascii=False, indent=1, sort_keys=True)
    (out_dir / f"{name}.chunks.json").write_text(body, encoding="utf-8")
    summary = {
        "chunks": len(records),
        "sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
        "pages": {p.page: {"status": p.status, "method": p.method} for p in pages},
        "needs_manual": [p.page for p in pages if p.status == "needs_manual"],
    }
    manifest_path = out_dir / "manifest.json"
    manifest = (
        json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    )
    manifest[name] = summary
    manifest_path.write_text(json.dumps(manifest, indent=1, sort_keys=True), encoding="utf-8")
    return summary


def load_index(kb_dir: Path = KB_DIR) -> dict[str, str]:
    import yaml

    taxonomy = yaml.safe_load((kb_dir / "taxonomy_synonyms.yaml").read_text(encoding="utf-8"))
    return kt.synonym_index(taxonomy["diseases"])


# -- commands -------------------------------------------------------------------------------------
def cmd_add(  # noqa: PLR0913 - keyword-only options for tests and the CLI
    source_id: str,
    *,
    file: Path | None = None,
    use_ocr: bool = True,
    kb_dir: Path = KB_DIR,
    out_dir: Path = OUT_DIR,
    timeout: float = PARSE_TIMEOUT_S,
) -> dict[str, Any]:
    registry = kb_sources.load_validated(kb_dir / "sources.yaml")
    doc = next((d for d in registry["documents"] if d.get("id") == source_id), None)
    if doc is None:
        raise IngestError("unknown_source")
    if doc.get("status") != "downloaded":
        raise IngestError("source_not_downloaded")
    path = file or (kb_dir / "raw" / f"{source_id}.pdf")
    if not path.is_file():
        raise IngestError("raw_file_missing", str(path.name))
    if path.stat().st_size > MAX_BYTES:
        raise IngestError("pdf_too_large")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != doc["sha256"]:
        raise IngestError("sha256_mismatch")
    check_bytes(data)
    pages = run_isolated(_extract_child, data, doc_language(doc), use_ocr, timeout=timeout)
    records = build_chunks(doc, pages, load_index(kb_dir))
    return write_output(source_id, records, pages, out_dir)


async def cmd_fetch(
    source_id: str, *, kb_dir: Path = KB_DIR, transport: Any = None
) -> dict[str, Any]:
    """Download one registered source into kb/raw. SSRF defence: the URL comes only from
    sources.yaml, its host must be on the allow-list, https only, redirects refused, size capped
    while streaming, and nothing is kept unless the SHA-256 is the pinned one."""
    from app.core.http import AllowListedClient, HTTPError, OutboundBlockedError

    registry = kb_sources.load_validated(kb_dir / "sources.yaml")
    doc = next((d for d in registry["documents"] if d.get("id") == source_id), None)
    if doc is None:
        raise IngestError("unknown_source")
    if doc.get("status") != "downloaded":  # no pinned hash yet: a person must look at it first
        raise IngestError("source_not_pinned")
    url = str(doc["url"])
    if url.startswith("http://"):  # some registry links are http; only ever fetched over https
        url = "https://" + url.removeprefix("http://")
    client = AllowListedClient(
        kb_sources.allowed_hosts(registry), read_timeout=60.0, transport=transport
    )
    try:
        data = await client.download(url, max_bytes=MAX_BYTES)
    except OutboundBlockedError as exc:
        raise IngestError("url_blocked", str(exc)) from exc
    except HTTPError as exc:
        raise IngestError("fetch_failed", type(exc).__name__) from exc
    finally:
        await client.aclose()
    if hashlib.sha256(data).hexdigest() != doc["sha256"]:
        raise IngestError("sha256_mismatch")
    check_bytes(data)
    raw = kb_dir / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    (raw / f"{source_id}.pdf").write_bytes(data)
    return {"source_id": source_id, "bytes": len(data), "sha256": doc["sha256"]}


def cmd_manual(
    *, file: Path = MANUAL_FILE, kb_dir: Path = KB_DIR, out_dir: Path = OUT_DIR
) -> dict[str, Any]:
    kb = json.loads(file.read_text(encoding="utf-8"))
    records = import_manual(kb, load_index(kb_dir))
    return write_output("manual_transcription", records, [], out_dir)


def cmd_status(out_dir: Path = OUT_DIR) -> dict[str, Any]:
    path = out_dir / "manifest.json"
    if not path.exists():
        return {}
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def processed_chunks(out_dir: Path = OUT_DIR) -> list[dict[str, Any]]:
    """Every chunk in kb/processed/*.chunks.json; refuses duplicate ids across files."""
    chunks: list[dict[str, Any]] = []
    for path in sorted(out_dir.glob("*.chunks.json")):
        chunks.extend(json.loads(path.read_text(encoding="utf-8")))
    if len({c["id"] for c in chunks}) != len(chunks):
        raise IngestError("duplicate_chunk_id")
    return chunks


async def cmd_load(
    *, embed: bool, kb_dir: Path = KB_DIR, out_dir: Path = OUT_DIR
) -> dict[str, Any]:
    """Upsert processed chunks (+ e5 embeddings when `embed`) into Postgres, system context."""
    from app.core.config import get_settings
    from app.db.session import make_engine, system_scope
    from app.rag import embedder as rag_embedder
    from app.rag import kb_store

    chunks = processed_chunks(out_dir)
    if not chunks:
        raise IngestError("nothing_processed", "run `ingest manual` or `ingest add` first")
    registry = kb_sources.load_validated(kb_dir / "sources.yaml")
    by_id = {d["id"]: d for d in registry["documents"]}
    missing = sorted({c["source_id"] for c in chunks} - set(by_id))
    if missing:
        raise IngestError("unregistered_source", ",".join(missing))
    documents = [
        kb_store.document_row(by_id[sid], doc_language(by_id[sid]))
        for sid in sorted({c["source_id"] for c in chunks})
    ]
    settings = get_settings()
    model = None
    if embed:
        model = rag_embedder.get_embedder(settings)
        if model is None:  # asked for vectors: fail closed rather than load half a KB silently
            raise IngestError("embedder_unavailable", rag_embedder.embedder_status())
    engine = make_engine(settings)
    try:
        async with system_scope(engine) as session:
            return await kb_store.load(session, documents, chunks, model)
    finally:
        await engine.dispose()


def _use_system_trust_store() -> None:  # pragma: no cover - depends on the machine
    """Verify TLS with the operating system's roots when `truststore` is installed (developer
    laptops behind a scanning proxy). Verification itself is never turned off."""
    try:
        import truststore
    except ImportError:
        return
    truststore.inject_into_ssl()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.rag.ingest")
    sub = parser.add_subparsers(dest="cmd", required=True)
    add = sub.add_parser("add", help="extract and chunk one downloaded source")
    add.add_argument("source_id")
    add.add_argument("--file", type=Path)
    add.add_argument("--no-ocr", action="store_true")
    fetch = sub.add_parser("fetch", help="download one registered, hash-pinned source")
    fetch.add_argument("source_id")
    manual = sub.add_parser("manual", help="import the reviewed transcription (D-033)")
    manual.add_argument("--file", type=Path, default=MANUAL_FILE)
    sub.add_parser("status", help="show what has been processed")
    load = sub.add_parser("load", help="upsert processed chunks into Postgres (system context)")
    load.add_argument("--no-embed", action="store_true", help="keyword search only")
    args = parser.parse_args(argv)
    try:
        if args.cmd == "fetch":
            _use_system_trust_store()
            result = asyncio.run(cmd_fetch(args.source_id))
        elif args.cmd == "add":
            result = cmd_add(args.source_id, file=args.file, use_ocr=not args.no_ocr)
        elif args.cmd == "manual":
            result = cmd_manual(file=args.file)
        elif args.cmd == "load":
            result = asyncio.run(cmd_load(embed=not args.no_embed))
        else:
            result = cmd_status()
    except (IngestError, kb_sources.SourcesError) as exc:
        sys.stderr.write(f"ingest refused: {exc}\n")
        return 2
    # summaries only (counts, statuses, hashes): never chunk text on the console
    sys.stdout.write(json.dumps(result, indent=1, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
