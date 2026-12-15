# Security review: phase 7, farmer app and offline

Date: 2026-12-15. Scope: current code for this phase's row in spec 16.21, on branch `taeen/ml`.
Method: review by Claude for Taeen (code read + targeted searches + the tests named below). Not a
replacement for a person's sign-off; no exploit testing beyond the automated suites.

| Control (spec 16.21) | Checked | Result |
|---|---|---|
| Service worker | `public/sw.js` has no fetch handler and no cache (push only, same-origin link) | OK |
| Outbox and logout | **Fixed today:** queued photos/voice turns had no owner and survived sign-out, so the next person on a shared phone could send them under their account. `clearOutboxes()` now runs on sign-out (`app/auth.tsx`, test `lib/outbox.test.ts`) | FIXED |
| Outbox integrity | same Idempotency-Key on retry; server re-validates every upload (phase 4 controls) | OK |
| Permissions-Policy | `camera=(self), microphone=(self), geolocation=(self)` in `infra/nginx/security-headers.conf` | OK |
| Coordinates | the app sends a coarse region code, not GPS | OK |

Open (LOW, accepted): a session that expires (401) keeps the queue so the same farmer can sign back in and send it; a different person signing in after an expiry would inherit it. Upgrade path: tag items with the user id and drop mismatches. No UNRESOLVED-HIGH.
