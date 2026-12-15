# Security review: phase 9, model selection, calibration, reports

Date: 2026-12-15. Scope: current code for this phase's row in spec 16.21, on branch `taeen/ml`.
Method: review by Claude for Taeen (code read + targeted searches + the tests named below). Not a
replacement for a person's sign-off; no exploit testing beyond the automated suites.

| Control (spec 16.21) | Checked | Result |
|---|---|---|
| Package validation | local classifier: registry entry (file, SHA-256, classes) and backend pin kept in sync by `tests/unit/test_leaf_classifier.py`; class list and preprocessing parity tested (`ml/tests/test_backend_parity.py`) | OK |
| Activation | no runtime activation endpoint exists: the model is chosen by config (`LEAF_CLASSIFIER_MODE`) and the file must match the pinned hash | OK |
| Honesty | displayed numbers come from `ml/reports/eval/classifier-v0.json`; `check_honesty` passes; model card cites the report | OK |
| Failure behaviour | missing/mismatched file, no runtime, error or timeout -> off, scan unaffected, reason on `/health` | OK |

Open findings: none. No UNRESOLVED-HIGH.
