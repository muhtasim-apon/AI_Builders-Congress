# Security review: phase 5 knowledge base and retrieval (D-058 to D-061)

Date: 2026-12-14. Scope: ingestion CLI (`app/rag/ingest.py`, incl. `fetch`), `core/http.py` `download`, kb tables and
RLS (migration 0007), `app/rag/retriever.py`, `services/scans.py` `retrieve`, admin KB API (`api/v1/admin_kb.py`,
`services/kb_admin.py`), fallback cards, `kb/banned_pesticides.yaml`.
Method: **the assistant that wrote the code reviewed its own diff** against spec 16.21 row 5. This is not an
independent review: the `/security-review` command was not run. A second person should read it before release.

| Area | Checked | Result |
|---|---|---|
| SSRF | URL comes only from `sources.yaml`; exact-host allow-list; https only; IP literals refused; redirects refused; operator CLI only, no URL or upload endpoint on the web | OK (`test_ingest_fetch.py`) |
| File integrity | SHA-256 must equal the pinned one before anything is written to `kb/raw` | OK; on 14 Dec it refused a bot-check page that BRRI's site returned instead of the PDF |
| PDF limits | 20 MB cap enforced while streaming, 50 pages, magic bytes, encrypted and zero-page files refused, parser in a child process with a timeout | OK (`test_ingest.py`) |
| Admin API | real admin only; farmer, reviewer, anonymous and demo admin get 404; writes need step-up; CSRF and rate limit; one audit row per change | OK (authz matrix, `test_admin_kb_api.py`) |
| RLS | FORCE RLS; farmers read chunks of active documents only; writes by system or real-tenant admin | OK (integration tests) |
| Retired documents | filtered in SQL; a database error gives no advice instead of falling back to the bundled search | OK; fixed in this review (it used to fall back to the bundled file, which could have cited a retired document) |
| Concurrent version writes | two admins could each record a KB version without the other's change | fixed in this review (advisory lock) |
| Logging and privacy | gap events hold disease code and counts, never the question; errors log the type only | OK |
| SQL | bound parameters; constants only in statement text | OK |

Accepted, low:
- DNS rebinding of an allow-listed host is not blocked separately: the fetch is an operator command, and TLS certificate
  and SHA-256 checks must both pass.
- While `RETRIEVER=legacy` (the live setting), retiring a document does not change advice. The API says so in every
  answer (`used_for_advice: false`).

Open findings: none above low.
