import { expect, test } from '../fixtures'
import { LOCALES, PUBLIC_SCREENS } from '../screens'

/**
 * Layout harness (spec 15.13, CC-40; gate step 15): every built public screen at the project's width
 * (360 / 768 / 1366) in both languages. Nothing may scroll sideways, the main landmark and one h1
 * are visible, and the page causes no CSP violation.
 */
for (const screen of PUBLIC_SCREENS) {
  for (const locale of LOCALES) {
    test(`layout: ${screen.id} (${locale}) @e2e`, async ({ page, cspViolations }) => {
      await page.emulateMedia({ reducedMotion: 'reduce' })
      await page.addInitScript((loc) => {
        window.localStorage.setItem('cg.ui.prefs', JSON.stringify({ locale: loc }))
      }, locale)
      await page.goto(screen.path)
      await expect(page.locator('main')).toBeVisible()
      await expect(page.locator('html')).toHaveAttribute('lang', locale)
      await expect(page.locator('h1').first()).toBeVisible()

      const overflow = await page.evaluate(() => {
        const doc = document.documentElement
        return doc.scrollWidth - doc.clientWidth
      })
      expect(overflow, 'page scrolls sideways').toBeLessThanOrEqual(1)
      expect(cspViolations).toEqual([])
    })
  }
}
