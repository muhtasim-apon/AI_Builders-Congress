# Security review: phase 3 leaf classifier + 15 Dec fixes (D-066 to D-069)

Date: 2026-12-15. Scope: branch `taeen/ml` (commits dcaedf6, a282500) against `main`.
Method: built-in `/security-review` run by Claude on this branch (high-confidence findings only).

| Area | Checked | Result |
|---|---|---|
| Model loading | file from `LEAF_CLASSIFIER_DIR` (operator config), SHA-256 pinned before `InferenceSession`; mismatch, missing runtime or load error -> off, reason on `/health` (fixed strings only) | OK |
| Untrusted image input | classifier sees only the already-validated, re-encoded scan JPEG; poor-quality photos skipped; 4 s cap; any exception logged by type only, scan unaffected | OK |
| Data exposure | opinion stored in the staff-only `triage` record; farmer view strips `triage` (`scans.py` farmer projection, unit test) | OK |
| PII / logging | no image bytes, user ids or coordinates logged by the new code | OK |
| Outbreak rule | reporter expression is static SQL (no user input); real tenant now stricter (distinct farmers); approval + step-up 2FA unchanged | OK |
| `/alerts/map-summary` | `days` is a bounded int (7-30) | OK |
| Error handling | DNS failure -> 503 problem+json, no internals; pre-ping discard limited to the ping, other errors still 500 | OK |
| Load runner | test-only; output dir inside a 0700 temp dir; certs chowned back to the host user | OK |
| Secrets | gitleaks history + working tree clean; `.mypy_cache` allowlisted (gitignored third-party cache) | OK |

Open findings: none. No UNRESOLVED-HIGH.
