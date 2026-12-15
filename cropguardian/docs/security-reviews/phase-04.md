# Security review: phase 4, scan pipeline

Date: 2026-12-15. Scope: current code for this phase's row in spec 16.21, on branch `taeen/ml`.
Method: review by Claude for Taeen (code read + targeted searches + the tests named below). Not a
replacement for a person's sign-off; no exploit testing beyond the automated suites.

| Control (spec 16.21) | Checked | Result |
|---|---|---|
| Upload hardening | `services/scans.process_image`: size cap, magic bytes (JPEG/PNG), `MAX_IMAGE_PIXELS` + DecompressionBombError, EXIF transpose then re-encode to JPEG without metadata; GPS-EXIF unit test | OK |
| Storage | presigned POST/GET with TTL (`core/storage.py`); bucket-public check refuses on doubt | OK |
| RLS / ownership | scans queries scoped by `user_id`; FORCE RLS verified by the gate's `check_rls` (0 unprotected); scan routes in `tests/security/authz_matrix.yaml` | OK |
| Idempotency | `Idempotency-Key` lookup before insert; outbox retries reuse the key | OK |
| Malicious client | the client sends only the photo and region; probabilities come from the server-side model call, so forged probabilities/GPS are not accepted inputs | OK |
| Model integrity | local classifier pinned by SHA-256 before load (D-066); Meta model is a remote API (no local weights) | OK |

Open findings: none. No UNRESOLVED-HIGH.
