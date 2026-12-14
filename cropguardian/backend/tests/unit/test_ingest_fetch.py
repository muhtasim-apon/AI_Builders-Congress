"""`ingest fetch`: SSRF defence and size limits (spec 10.2, 16.21 row 5; D-061)."""

from __future__ import annotations

import asyncio
import hashlib

import httpx
import pytest
import yaml

from app.rag import ingest
from tests.kb_pdf_factory import unicode_pdf

PDF = unicode_pdf([["ধান"]])
DOC = {
    "id": "t_doc",
    "title": "t",
    "publisher": "p",
    "url": "https://kb.example.org/a.pdf",
    "edition_date": "2020",
    "language": "bn",
    "licence_note": "l",
    "retrieved_at": "2026-12-14",
    "sha256": hashlib.sha256(PDF).hexdigest(),
    "bytes": len(PDF),
    "extraction": "text",
    "status": "downloaded",
}


def fetch(tmp_path, handler=None, **over):
    """(result or refusal code, URLs actually requested)."""
    seen: list[str] = []

    def record(request):
        seen.append(str(request.url))
        return (handler or (lambda _r: httpx.Response(200, content=PDF)))(request)

    doc = {k: v for k, v in {**DOC, **over}.items() if v is not None}
    (tmp_path / "sources.yaml").write_text(yaml.safe_dump({"documents": [doc]}), encoding="utf-8")
    try:
        result = asyncio.run(
            ingest.cmd_fetch("t_doc", kb_dir=tmp_path, transport=httpx.MockTransport(record))
        )
    except ingest.IngestError as exc:
        return exc.code, seen
    return result, seen


def raw(tmp_path):
    return tmp_path / "raw" / "t_doc.pdf"


def test_fetch_keeps_a_file_with_the_pinned_hash(tmp_path):
    result, _ = fetch(tmp_path)
    assert result["bytes"] == len(PDF) and raw(tmp_path).read_bytes() == PDF


def test_http_links_are_only_ever_fetched_over_https(tmp_path):
    _, seen = fetch(tmp_path, url="http://kb.example.org/a.pdf")
    assert seen == ["https://kb.example.org/a.pdf"]


@pytest.mark.parametrize("host", ["127.0.0.1", "169.254.169.254", "[::1]", "10.0.0.5"])
def test_ip_addresses_are_never_requested(tmp_path, host):
    code, seen = fetch(tmp_path, url=f"https://{host}/a.pdf")
    assert code == "url_blocked" and seen == [] and not raw(tmp_path).exists()


def test_redirects_are_not_followed(tmp_path):
    code, seen = fetch(
        tmp_path, lambda _r: httpx.Response(302, headers={"location": "http://169.254.169.254/"})
    )
    assert code == "url_blocked" and len(seen) == 1


def test_oversized_body_is_cut_off_while_streaming(tmp_path, monkeypatch):
    monkeypatch.setattr(ingest, "MAX_BYTES", 1000)
    sent = 0

    async def endless():
        nonlocal sent
        while True:  # no Content-Length: only the running total can stop this
            sent += 400
            yield b"x" * 400

    code, _ = fetch(tmp_path, lambda _r: httpx.Response(200, content=endless()))
    assert code == "url_blocked" and sent <= 2000 and not raw(tmp_path).exists()


def test_changed_file_failed_request_and_unpinned_source_are_refused(tmp_path):
    def fail(_r):
        raise httpx.ConnectError("no route")

    changed, _ = fetch(tmp_path, lambda _r: httpx.Response(200, content=b"%PDF-evil"))
    assert changed == "sha256_mismatch"
    assert fetch(tmp_path, fail)[0] == "fetch_failed"
    assert fetch(tmp_path, lambda _r: httpx.Response(404))[0] == "url_blocked"
    code, seen = fetch(tmp_path, status="candidate_not_downloaded", sha256=None)
    assert code == "source_not_pinned" and seen == []
    assert not raw(tmp_path).exists()


def test_unknown_source_exits_2(monkeypatch, capsys):
    monkeypatch.setattr(ingest, "_use_system_trust_store", lambda: None)
    assert ingest.main(["fetch", "nope"]) == 2
    assert "unknown_source" in capsys.readouterr().err


def test_pdf_without_pages_is_refused(monkeypatch):
    import pdfplumber

    class Empty:
        doc, pages = object(), ()

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    monkeypatch.setattr(pdfplumber, "open", lambda _f: Empty())
    with pytest.raises(ingest.IngestError) as err:
        ingest.extract_pages(PDF, "bn", None)
    assert err.value.code == "pdf_no_pages"
