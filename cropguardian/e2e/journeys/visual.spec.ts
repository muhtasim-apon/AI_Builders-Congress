import { expect, test } from '../fixtures'
import { LOCALES, THEMES } from '../screens'

/**
 * Visual regression (spec 19.6 step 17): landing, demo, login and 404 in light/dark and bn/en at
 * 360 and 1366 wide. Baselines live in __screenshots__/<project>/ and are updated on purpose only
 * (`npx playwright test visual --update-snapshots`), never to make a failing gate pass.
 * Video, canvas and live numbers are masked; motion is reduced so frames are stable.
 */
const SCREENS = [
  { id: 'landing', path: '/' },
  { id: 'demo', path: '/demo' },
  { id: 'login', path: '/login' },
  { id: 'not-found', path: '/this-page-does-not-exist' },
]

for (const screen of SCREENS) {
  for (const theme of THEMES) {
    for (const locale of LOCALES) {
      test(`visual: ${screen.id} (${theme}, ${locale}) @e2e`, async ({ page }) => {
        await page.emulateMedia({ colorScheme: theme, reducedMotion: 'reduce' })
        await page.addInitScript(
          ({ loc, th }) => {
            window.localStorage.setItem('cg.ui.prefs', JSON.stringify({ locale: loc, theme: th }))
          },
          { loc: locale, th: theme },
        )
        await page.goto(screen.path)
        await expect(page.locator('main')).toBeVisible()
        await page.evaluate(() => document.fonts.ready)
        await expect(page).toHaveScreenshot(`${screen.id}-${theme}-${locale}.png`, {
          animations: 'disabled',
          caret: 'hide',
          mask: [page.locator('video, canvas, [data-live]')],
          maxDiffPixelRatio: 0.02,
        })
      })
    }
  }
}
