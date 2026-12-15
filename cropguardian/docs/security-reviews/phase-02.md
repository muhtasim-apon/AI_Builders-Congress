# Security review: phase 2, design system, shells, landing

Date: 2026-12-15. Scope: current code for this phase's row in spec 16.21, on branch `taeen/ml`.
Method: review by Claude for Taeen (code read + targeted searches + the tests named below). Not a
replacement for a person's sign-off; no exploit testing beyond the automated suites.

| Control (spec 16.21) | Checked | Result |
|---|---|---|
| CSP-compatible build | `scripts/check-csp-compat.mjs` in `npm run build`; layout/a11y specs assert 0 CSP violations at 360/768/1366 | OK |
| Fetch wrapper | `src/lib/api.ts`: CSRF header, 401 -> sign-in, 403 csrf retry, 429 Retry-After, 503 "waking"; unit tests in `api.test.ts` | OK |
| Route guards | `e2e/journeys/shells.spec.ts`: signed out, `/app`, `/app/scan`, `/review`, `/admin` all end on sign-in | OK |
| Dangerous DOM sinks | no `dangerouslySetInnerHTML`, `innerHTML=`, `eval`, `new Function`, `document.write` in `src/` | OK |
| Storage | localStorage holds only UI prefs and a coarse region (allow-listed, `forbidden-ok`) | OK |
| Accessibility | axe: 0 serious/critical on 7 public screens x 2 themes x 2 languages x 3 widths (84/84) | OK |
| 3D chunk isolation | hero is now photo/video (`LivingEarth.tsx`); no three.js in the initial bundle; budgets OK | OK |

Open findings: none. No UNRESOLVED-HIGH.
