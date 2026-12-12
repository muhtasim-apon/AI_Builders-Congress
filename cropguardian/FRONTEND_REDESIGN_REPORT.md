# Living Earth Intelligence redesign

Baseline: `57deeb8`; branch: `redesign/living-earth`. The original local brief is preserved in the workspace as `prompt.local-backup.80261e5ddbd94ad3964be2b140a9da3a.md` (the repository's `prompt.md` is a directory of older deployment notes).

## Verification checklist

- [x] Inspect the three supplied reference boards and read the complete local brief.
- [x] Audit current routes, scan API, identity guards, knowledge sources, offline queue and staff permissions.
- [x] Centralized Bengal Harvest tokens, typography and accessible contrast (`tokens.css`/`tokens.ts`, contrast tests pass).
- [x] Reusable botanical graphics and motion controls (`components/app/LivingEarth.tsx`).
- [x] Responsive public, farmer, authentication and staff shells.
- [x] Landing and all existing farmer workflows.
- [x] Authentication, sessions, trust, errors, reviewer and administrator pages.
- [x] Licensed responsive media and asset credits (still photograph; no licensed video, see `ASSET_CREDITS.md`).
- [x] Build, type check, lint and unit tests.
- [x] Browser route, viewport, accessibility and interaction verification (synthetic API fixtures).
- [x] Final consistency review and evidence.

## Scope grounded in code

The implemented SPA exposes landing, login/staff login, registration, OTP, password recovery/reset, invite acceptance, TOTP login/setup, demo selection, sessions, farmer home/scan/result/history/alerts/more, reviewer alerts/statistics, admin and public trust routes. The backend supplies scans, knowledge-source metadata, alerts and staff division counts. It does not expose a conversational assistant or geographic boundary service, so no assistant screen or surveillance map was invented; reviewer navigation keeps those entries disabled. The frontend has an IndexedDB upload queue but no registered service worker or web manifest. Illustrative reference features are not evidence of working functionality.

No backend contract, permission or diagnosis threshold changed.

## Fixes made during final review

- Language switch rendered mis-encoded text instead of বাংলা (UTF-8 decoded as Latin-1); restored.
- Staff pages (admin, reviewer) shrank to their content width because the grid item used auto margins; `.earth-main` now fills its column.
- Farmer home had dropped existing features: the confident-answers ring, the list of diseases the model recognises, and the SIMULATED badge for demo sessions. They are restored in the new visual language (route-guard tests depended on them).
- Bottom tab bar labels were 11 px at 80% opacity (4.4:1, axe failure); now 12 px+ at full opacity.
- Added `GeographicPulse` and `ResponsiveVideo` (named in the brief). The hero uses `ResponsiveVideo` with no sources, so it renders the licensed still until licensed footage exists.
- `e2e/visual_redesign.py` stopped before its interaction checks (ambiguous language-button selector); it is now scoped to the header.

## Results (12 December 2026, local Windows machine)

| Check | Result |
| --- | --- |
| `npm run typecheck` | pass |
| `npm run lint` (ESLint, Prettier) | pass |
| `npm test` (Vitest) | 19 files, 266 tests pass |
| `npm run build` (CSP check, budgets) | pass; initial JS 156.7 KB / 170 KB, Bangla fonts 73.9 KB / 120 KB |
| `python e2e/visual_redesign.py` | 25 routes × 7 widths (320–1920 px): no horizontal overflow, no broken images, one `h1` each, no axe WCAG 2.1 AA violations at 390 px; upload→result, text size, language and dark theme interactions pass |

The browser checks use synthetic API fixtures (`runs/redesign/verification.json`). They are visual and interaction evidence only, not live backend validation. Unit tests were run with `--testTimeout=30000` because this machine was under heavy load; with the default 5 s timeout some lazy-route tests timed out without assertion failures.

## Typography refinement (follow-up)

Noto Sans Bengali replaces Hind Siliguri for all Bangla. English uses Manrope for display headings and Inter for body text and numbers. A token scale (`--fs-*`, `--fw-*`, `--lh-*`) now drives headings, buttons, navigation, statistics and Tailwind sizes; see `DESIGN_SYSTEM.md`. Fixes found while checking it:

- Bangla line-height overrides were out-ranked by `:root[data-theme]`, so headings sat at 1.1–1.22. The type tokens moved to the plain `:root` block, and Bangla headings now use 1.3–1.4.
- tailwind-merge treated the new `text-button` size as a colour and removed white button labels (axe contrast failure). Fixed in `cn.ts`, with a regression test.
- At 130% text size, bottom-tab labels overlapped their icons; the bar now grows. The chart's "view as table" toggle no longer wraps to three lines on narrow screens.

Verified on 12 December 2026: `npm run lint`, 20 test files / 276 tests, `npm run build` (Bangla fonts 89.8 KB / 120 KB), and `e2e/visual_redesign.py` (175 route/width checks, no overflow, no axe violations), plus Bangla and English screenshots at 320, 390 and 1440 px and at 130% text.

## Not measured / remaining limitations

- LCP, INP and CLS were not measured on throttled devices; no performance claim is made.
- No licensed Bangladesh rice-field video was acquired; the hero uses a CC BY-SA photograph.
- Assistant, national surveillance map, knowledge-library articles and educational videos are not implemented because the backend does not provide them.
- PWA service worker/manifest does not exist yet; offline support is the existing IndexedDB outbox.
- Screen-reader and real low-end Android testing were not performed.
