import { expect, test } from '../fixtures'

/**
 * Shells (spec 20 Phase 2 item 5; gate step 15). The public shell is walked at every width. The farmer
 * and staff shells sit behind the route guards: signed out, they must send the visitor to sign-in and
 * never render their content. Signed-in shells are walked by p1-identity.spec.ts and voice.spec.ts,
 * which run where a test CAPTCHA bypass exists (the local stack requires a real CAPTCHA).
 */
test('public shell: landmarks, sign-in link, no sideways scroll @e2e', async ({
  page,
  cspViolations,
}) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.goto('/')
  await expect(page.locator('header').first()).toBeVisible()
  await expect(page.locator('main')).toBeVisible()
  await expect(page.locator('a[href="/login"]').first()).toBeAttached()
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  )
  expect(overflow).toBeLessThanOrEqual(1)
  expect(cspViolations).toEqual([])
})

for (const path of ['/app', '/app/scan', '/review', '/admin']) {
  test(`guarded shell ${path} sends a signed-out visitor to sign in @e2e`, async ({ page }) => {
    await page.goto(path)
    await expect(page).toHaveURL(/\/(login|staff)(\?|$)/)
    await expect(page.locator('main')).toBeVisible()
  })
}
