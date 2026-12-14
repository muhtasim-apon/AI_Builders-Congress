# Phase 5 — Knowledge base & retrieval (Salwa)

Skills loaded: cropguardian-safety; Claude-provided pdf skill (the repo copy is proprietary and not committed).

## 17 Oct section (executed 2026-10-21)
Scope: `kb/sources.yaml` + licences; start downloading PDFs into `kb/raw` (gitignored).

Built: `kb/sources.yaml` (15 downloaded documents with real SHA-256, sizes, page counts, extraction status; 2 candidates; 4 declared
gaps); `backend/app/rag/sources.py` validator + exact-host SSRF allow-list; 41 tests.
Findings: BRRI Knowledge Bank has nine disease factsheets and a 30-page five-disease guide; **none has usable text** (nine have no
text layer, Kholpora has a legacy-font layer) → OCR is the critical path for Phase 5. DAE publishes an extension manual (English) and a
pest-list report. IRRI's rice-diseases site is reachable; the IRRI Knowledge Bank host did not respond. **No official
banned-pesticide list found** (1985 Rules contain none; secondary sources disagree) → lead: `ppw.krishi.gov.bd` cancelled list export.
All licences recorded as "not stated / redistribution not obtained". Nothing is expert-reviewed.
Exit check: every document has publisher/edition/licence note → **met** (some fields marked UNVERIFIED).
Next (18 Oct): OCR path (Tesseract `ben`), extraction + chunking CLI, legacy-font detection tests.

---

## 14 Dec 2026 - completion plan for Salwa's rows (approved by Apon)
Full master plan: six stages (corpus + ingestion, embeddings + pgvector, hybrid retriever + eval, validator V1-V10 +
advice cache, red-team + admin KB API + hardening, gates + docs + live cut-over). Decisions taken by Apon on 14 Dec:
full hybrid (e5-small int8 ONNX + Supabase pgvector + RRF, keyword-only fallback); OCR path built and tested but the
reviewed transcription stays the live content; chemical advice stays off unless every banned-list entry has an
official source and Salwa signs off. Live label set = 9 BRRI diseases + healthy (not the spec's 7 classes).

### Stage 1 progress (14 Dec)
- DONE `kb/taxonomy_synonyms.yaml` (live label set; every name traced to the factsheet title, the KB display name,
  the PDF file name or the app's i18n; nothing invented).
- DONE `kb/brand_terms.yaml` (superset of today's validator BLOCKED_TERMS; test enforces "extend, never shrink").
- DONE `app/domain/kb_text.py` (pure): legacy-font/empty-page triage, OCR confidence rule, NFC normalisation and
  digit matching form, header/footer removal, heading-aware chunker (cap always respected, overlap kept),
  disease and topic tagging. `tests/unit/test_kb_text.py`: 42 tests, 100 % branch coverage.
- TODO `kb/banned_pesticides.yaml` (official sourcing), ingestion service + CLI (`app/rag/ingest.py`: fetch via
  the allow-list, pdfplumber, Tesseract in Docker), PDF fixtures, SSRF/PDF-limit tests.

## 18 Oct section (implemented 14 Dec 2026): extraction + chunking
**Skills loaded:** pdf, cropguardian-safety.
**Scope (Gantt):** ingestion CLI: legacy-font detection, OCR path, normalisation, chunker, tagger
(`kb/taxonomy_synonyms.yaml`). **Exit check:** extraction tests on Unicode vs legacy-font fixtures green.

**Files**
- new `app/rag/ingest.py`: PDF limits, extraction, OCR, chunk building, `python -m app.rag.ingest add|manual|status`.
- new `tests/kb_pdf_factory.py`: makes fixture PDFs in memory (a Unicode Bangla text layer via a tiny Type 3
  font with a ToUnicode map; a legacy-font page; an image-only page). No third-party file or font is committed.
- new `tests/unit/test_ingest.py`; done earlier: `app/domain/kb_text.py` + tests (pure steps).
- `requirements.txt`: `pdfplumber==0.11.11` (brings pdfminer.six, pypdfium2), `pytesseract==0.3.13`.
- `Dockerfile`: `tesseract-ocr` + `tesseract-ocr-ben` so the OCR path can run in the image.

**Order:** factory → limits + extraction → OCR path → chunk building → manual import → CLI → tests → checks.
**Migrations / endpoints / screens:** none today (DB tables 19 Oct; admin KB API 22 Oct).
**Output:** `kb/processed/<source_id>.chunks.json` (gitignored: attribution-only licences) + `manifest.json`.
Input PDFs: `kb/raw/<source_id>.pdf`, SHA-256 must equal `sources.yaml`. Network fetch comes with the SSRF tests
on 22 Oct.

**§16.21 row 5 controls today:** PDF limits (20 MB, 50 pages, `%PDF-` magic, encrypted PDFs refused) and a parser
timeout (extraction runs in a child process, killed after 60 s); SHA-256 pinning of inputs; nothing executes PDF
content (text extraction only). Allow-list/SSRF, admin-only routes and retired-document filters: 20-22 Oct.

**Corner cases:** CC-45 (legacy font → OCR → `needs_manual` excluded; never garbage chunks; OCR unavailable →
`needs_manual`). CC-44 lands with the cache (Stage 4).

**Tests by layer:** unit (pure `kb_text`, 100 % branch); service (`ingest`: Unicode vs legacy-font vs image-only
fixtures, OCR stub high/low confidence, OCR missing, OCR returning legacy text, too large, not a PDF, too many pages,
encrypted, SHA mismatch, parser timeout, chunk ids unique and stable, disease/topic tags, manual import of the
39-chunk transcription keeps text byte-identical). No permission tests today: the CLI is operator-only and
the API routes arrive on 22 Oct.

**Tagging rule:** a chunk's disease comes from the synonyms in its text; a chunk naming no disease inside a
single-disease factsheet (`disease_hint_verified: true`) takes that disease; otherwise `general`.
Token counts use a whitespace count until the e5 tokenizer arrives on 19 Oct (then chunk sizes are re-checked).

**Gate:** `make gate PHASE=5` still runs step 0 only; the P5 steps are added on 22 Oct.
**Risks:** Tesseract is not installed on this laptop, so real OCR quality is not measured today (only the stubbed
path). `kb/raw/` is empty here, so `add` is exercised on fixtures only.

### 18 Oct result (14 Dec): DONE
- Exit check green: Unicode Bangla fixture extracted as-is; legacy-font fixture never indexed (needs_manual without
  OCR, kept only with confident Bangla OCR); image-only pages OCR'd or excluded. `tests/unit/test_ingest.py` (41) +
  `test_kb_text.py` (43; `kb_text.py` 100 % branch). Full unit suite 867 passed, 1 skipped (fcntl on Windows).
- `python -m app.rag.ingest manual` -> 39 chunks, text byte-identical, sha256 8a871ced…; `add` refuses
  `raw_file_missing` here (kb/raw is empty on this laptop: re-download on 22 Oct with the allow-listed fetcher).
- Deviation (D-058): ingestion is operator/CI-only; PDF libraries in requirements-dev, no Tesseract in the API image.
- Noted for 19 Oct: the transcription chunks are 18-146 words, below the spec's 300-500 tokens. Keep them as-is
  (one factsheet section each, already contextualised, D-037) and measure Recall@8 before deciding to merge.
- Not measured: real OCR quality (Tesseract not installed here).

## 19 Oct section (implemented 14 Dec 2026): embeddings + kb tables + ingest
Gantt: export multilingual-e5-small to ONNX int8 + parity; kb tables, RLS, indexes; ingest chunks; review Apon's P1
PRs. Exit check: embedder parity test; chunks searchable. Skills: cropguardian-safety.
1. `ml/cg_ml/export/embedder.py`: download the pinned fp32 ONNX + tokenizer (sha256 checked), quantise int8, write
   `ml/registry/embedder-e5-small.json`. Parity script `backend/scripts/embedder_parity.py` (cos >= 0.99, 50 sentences).
2. `backend/app/rag/embedder.py`: query:/passage: prefixes, mean pool + L2, 512 tokens, lazy shared instance,
   `EMBEDDINGS_MODE` hybrid|keyword_only (default), failures degrade to keyword_only with a reason.
3. Migration 0007 + `infra/supabase/0007_kb.sql`; RLS: read active, write system / real-tenant admin.
4. `app/rag/kb_store.py` + `ingest load`: upsert documents/chunks, re-embed changed only, delete stale, record
   `kb_version`.
5. Tests: unit (embedder, kb_store), integration (RLS, retired hidden, demo admin refused, idempotent load, version
   changes, CHECKs, keyword + vector search). Deviations: D-059.

### 19 Oct result (14 Dec): DONE
Parity per-channel int8: min 0.99485 / mean 0.99634 (per-tensor failed 0.978, recorded). 39 chunks loaded with
embeddings; vector top-3 contains the asked disease (tungro, rice_blast, ufra); keyword search finds tungro chunks
as a farmer. All suites green (see PROGRESS). P1 PR review: P1 shipped earlier with its security review on file.

## 20 Oct section (implemented 14 Dec 2026): hybrid retrieval
Plan: pure fusion in `app/domain/rag_fusion.py` (RRF k=60, page cap, gate, metrics), SQL in `app/rag/retriever.py`
(vector top-20 + keyword top-20, filters inside each ranker, at most 3 statements), wired into `ScanService` behind
`RETRIEVER`; golden set and `python -m app.rag.golden eval`. Deviations: D-060.
### 20 Oct result: DONE
RRF, filter, retired-document and gate tests pass. First Recall@8 recorded in `runs/eval/retrieval-2026-12-14.json`:

| Setting | Recall@8 | hit@3 | MRR@8 |
|---|---|---|---|
| legacy, disease known (live) | 1.00 | 0.94 | 0.76 |
| hybrid, disease known | 1.00 | 0.84 | 0.70 |
| legacy, no disease | 0.64 | 0.45 | 0.48 |
| hybrid, no disease | 0.74 | 0.56 | 0.53 |

Questions are team-authored, not expert-validated. The live app stays on legacy.

## 21 Oct section (implemented 14 Dec 2026): banned list, fallback cards, golden set, eval CLI
### 21 Oct result: DONE, with one gap
- Golden set: 62 questions + 6 off-topic. Every fallback-card citation resolves (9 diseases, healthy, general; bn + en).
- Banned list: carbofuran only. A complete official list was not found, so chemical advice stays off (D-061).

## 22 Oct section (implemented 14 Dec 2026): gate, SSRF, admin KB API
Built: `ingest fetch`, admin KB endpoints (documents, retire, activate, reindex, gaps), P5 gate steps,
`docs/security-reviews/phase-05.md`. Validator V1-V10 on the same Gantt row belongs to P6 and is not done here.
Manual check, query "ব্লাস্ট" at stage "কুশি": the top 5 chunks are all from the BRRI blast factsheet, pages 1-2.
**Still needs a person:** comparing a citation's page with the PDF. BRRI's site now shows automated downloads a
bot-check page, so open the PDF in a browser. The gate result is in PROGRESS.md.
