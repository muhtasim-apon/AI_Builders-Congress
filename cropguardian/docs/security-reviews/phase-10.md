# Security review: phase 10, staff console and Trust Centre

Date: 2026-12-15. Scope: current code for this phase's row in spec 16.21, on branch `taeen/ml`.
Method: review by Claude for Taeen (code read + targeted searches + the tests named below). Not a
replacement for a person's sign-off; no exploit testing beyond the automated suites.

| Control (spec 16.21) | Checked | Result |
|---|---|---|
| Admin bundle separation | admin pages are a lazy chunk (`AdminHome`), budgets script checks the chunk graph; non-admins get 404 from admin APIs (`hide_as_404`, authz matrix) | OK |
| Step-up on sensitive actions | `kb:write`, invites, recovery codes and `alerts:decide` require a fresh step-up 2FA (`core/authz.py`); demo admins cannot invite | OK |
| Audit | hash-chained audit rows with `core/audit.verify_chain` | OK |
| Test-only routes | `api/v1/test_support.py` mounted only when `CG_ENV=test` | OK |

Open findings: none. No UNRESOLVED-HIGH.
