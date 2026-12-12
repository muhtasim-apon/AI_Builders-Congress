# Living Earth Intelligence

The public experience is cinematic, the farmer experience task-focused, and the staff experience analytical. Existing route permissions and API contracts are unchanged.

## Bengal Harvest

Brand anchors are Deep Canopy `#102D26`, Paddy Emerald `#246B50`, Young Rice `#91B77B`, Harvest Gold `#D6AC58`, Morning Ivory `#F7F6EF`, Fertile Earth `#59483B`, River Mist `#DCE9E5` and Obsidian `#14231F`.

`frontend/src/design/tokens.css` defines canopy, mist, harvest, intelligence and dawn gradients. Semantic colors are mirrored in `tokens.ts`. Small warning/information text uses darker contrast-adjusted shades rather than the decorative brand colors. Gold controls use Obsidian text. Dark theme retains independent readable semantic pairs.

## Typography and layout

Fonts are chosen by language, not forced into one family. **Noto Sans Bengali** sets all Bangla text, including headings, buttons, navigation and forms. **Manrope** sets English display and section headings. **Inter** sets English body text, labels and numbers. Everything is self-hosted WOFF2 with `font-display: swap` and system fallbacks; the official logo keeps its own typography.

Tokens live in `frontend/src/design/tokens.css` (plain `:root` block) and Tailwind reads them:

| Token | Use | English / Bangla, 320 → 1440 px |
| --- | --- | --- |
| `--fs-hero` | landing hero, weight 700 | 30–56 / 34–63 px |
| `--fs-page` | page `h1`, weight 600 | 24–36 / 27–40 px |
| `--fs-section` | section `h2`, weight 600 | 22–32 / 25–36 px |
| `--fs-card` (`text-card`) | card and panel headings, weight 600 | 18–22 / 20–25 px |
| `--fs-stat` (`text-stat`) | statistics, Inter 600, tabular | 24–32 / 27–36 px |
| `--fs-body` | body, weight 400 | 16 / 18 px |
| `--fs-button`, `--fs-button-lg` | buttons, weight 500–600 | 15–16 / 17–18 px |
| `--fs-nav` | navigation, weight 500 | 15 / 17 px |
| `--fs-small`, `--fs-caption` | secondary text, captions | 14, 13 / 16, 15 px |

Sizes are `rem` against a 16 px English root and an 18 px Bangla root (spec 15.1, Bangla +2 px), so one `clamp()` gives each language its range; the text-size preference scales both. Line heights switch with `html[lang]`: English body 1.55 and headings 1.22; Bangla body 1.65, headings 1.4 and display 1.3, leaving room for কার, ফলা and যুক্তাক্ষর. Tailwind's `text-xs`…`text-3xl` use these line heights instead of fixed `rem` values. Bangla is never letter-spaced; only English headings get slight negative tracking. Embedded text carries `lang`, so a Bangla disease name on an English page still renders in Noto Sans Bengali. Analytical numbers use tabular figures.

Bangla ships two weights, 400 and 600 (about 90 KB, within the 120 KB budget, DECISIONS D-026). A request for 500 resolves to 400 and 700 to 600 by CSS font matching, so no synthetic bold is drawn. Adding a third Bangla weight would exceed the budget.

`frontend/src/lib/cn.ts` registers the token font sizes with tailwind-merge; otherwise `text-button` is mistaken for a colour and removes the label colour.

Reading lines remain bounded. Preferences expose larger text and reduced motion.

Public pages use an editorial 1320px composition. Farmer screens expand to two useful columns on desktop and a single column on mobile. Desktop farmer navigation is a sidebar; mobile retains the five labeled tabs. Authentication uses a botanical split layout, collapsing to a short introduction and form. Staff views use real tenant-scoped metrics and accessible table alternatives.

## Components

`LivingEarth.tsx`: `AtmosphericGradient`, `LivingFieldContours`, `BotanicalGrowth`, `RiceVeinPattern`, `IntelligenceNetwork`, `GeographicPulse`, `CropScanAnimation`, `SectionReveal`, `MotionToggle`, `ResponsiveVideo`, `FieldPhotograph`.

`GeographicPulse` is a staggered ripple (`--duration-pulse`, 1.2 s) marking a point of attention; it never encodes a count, severity or exact location. `ResponsiveVideo` plays a muted loop only when licensed sources exist and motion and data saving allow it; otherwise it renders the licensed still. `HERO_VIDEO_SOURCES` is intentionally empty until licensed footage is recorded in `ASSET_CREDITS.md`.

`earth.css` holds composition and graphic styling. Existing buttons, forms, dialogs, badges, cards, toasts and error components continue using semantic tokens. The official `LogoMark` is unchanged.

## Motion and media

CSS transform/opacity motion is restrained. Ambient contours use a 24-second cycle; connected nodes use a 1.2-second pulse. Intersection and document visibility suspend decorative motion. OS/in-app reduced motion disables animation; a visible control allows pausing it. Scanning animation appears only while the actual request is pending and never implies a percentage or lesion localization.

The hero uses a locally served licensed responsive Bangladesh photograph with a dark reading overlay. There is no autoplay video. `ASSET_CREDITS.md` records provenance and the static fallback decision.

## Evidence and uncertainty

Never replace empty data with illustrative counts. Confidence bands retain the original uncertainty notice. Demo labels remain purple. Alerts retain reviewer approval and the unverified label. A newly submitted photo can appear on its result from a single in-memory preview; historical results explain why the photo is unavailable. The preview is cleared on logout/session expiry and page reload, and never sent to persistent storage by this feature.
