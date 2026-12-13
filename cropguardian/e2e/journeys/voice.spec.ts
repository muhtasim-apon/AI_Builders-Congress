import { execFileSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import type { Page } from '@playwright/test'
import { expect, test } from '../fixtures'

/**
 * Voice agent journeys (plan.md P8, milestone M3) on the local stack, 360 px, Bangla and English.
 *
 * Needs: API (Apon's voice backend, DECISIONS D-044/D-052) with CG_ENV=test VOICE_MODE=live
 * STT_PROVIDER=fake (fixed transcript, no network) and
 * the built SPA (`vite preview`) as E2E_BASE_URL. The production CSP from frontend/vercel.json is
 * added to every page here (minus upgrade-insecure-requests: the local stack is plain http).
 * Chromium only: the microphone is Chromium's fake capture device (a beep, never a real voice clip).
 * Journey 1 needs a ready photo result: backend/scripts/e2e_seed_voice.py seeds a SIMULATED
 * medium-confidence brown spot scan for the demo farmer and prints its id.
 */
const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..')
const readJson = (path: string) => JSON.parse(readFileSync(resolve(ROOT, path), 'utf-8'))
const STRINGS = {
  bn: readJson('frontend/src/i18n/bn.json'),
  en: readJson('frontend/src/i18n/en.json'),
}
const CSP = (
  readJson('frontend/vercel.json').headers[0].headers as {
    key: string
    value: string
  }[]
)
  .find((h) => h.key === 'Content-Security-Policy')!
  .value.replace(/;\s*upgrade-insecure-requests/, '')
// backend/app/services/stt.py FAKE_TRANSCRIPT (STT_PROVIDER=fake)
const FAKE_TRANSCRIPT = 'ধানের পাতায় বাদামি দাগ, চার পাঁচ দিনে বাড়ছে'
const BROWN_SPOT = { bn: 'বাদামি দাগ রোগ', en: 'Brown spot' }
const ROUND = (
  readJson('backend/app/data/clarify_questions.json').questions as {
    id: string
    options: { id: string; text_bn: string; text_en: string }[]
  }[]
)
  .find((q) => q.id === 'spot_shape')!
  .options.find((o) => o.id === 'spot_shape.round_brown')!
const SMALL_ROUND = { bn: ROUND.text_bn, en: ROUND.text_en }

type Locale = 'bn' | 'en'

function seedScan(): string {
  if (process.env.VOICE_SCAN_ID) return process.env.VOICE_SCAN_ID
  const python = resolve(
    ROOT,
    'backend/.venv',
    process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python',
  )
  return execFileSync(python, ['scripts/e2e_seed_voice.py'], {
    cwd: resolve(ROOT, 'backend'),
  })
    .toString()
    .trim()
}

function s(locale: Locale) {
  const v = STRINGS[locale].voice
  const fill = (text: string, values: Record<string, string>) =>
    text.replace(/\{\{(\w+)\}\}/g, (_, k: string) => values[k] ?? '')
  return { v, fill, sources: STRINGS[locale].cg.result.sourcesTitle as string }
}

async function api(page: Page, method: string, path: string, body?: unknown) {
  return page.evaluate(
    async ({ method, path, body }) => {
      const csrf = (await (await fetch('/api/v1/auth/csrf', { credentials: 'include' })).json())
        .csrf_token as string
      const r = await fetch(path, {
        method,
        credentials: 'include',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
        body: body === undefined ? undefined : JSON.stringify(body),
      })
      const raw = await r.text()
      return { status: r.status, json: raw ? JSON.parse(raw) : null }
    },
    { method, path, body },
  )
}

/** Demo farmer, chosen locale, no voice consent yet (the demo farmer is shared between runs). */
async function start(page: Page, locale: Locale) {
  await page.addInitScript((loc) => {
    window.localStorage.setItem('cg.ui.prefs', JSON.stringify({ locale: loc }))
  }, locale)
  await page.goto('/')
  expect((await api(page, 'POST', '/api/v1/__test__/reset-limits')).status).toBe(204)
  const login = await api(page, 'POST', '/api/v1/demo/session', {
    role: 'DEMO_FARMER',
    captcha: 'bypass',
  })
  expect(login.status).toBeLessThan(300)
  const consent = await api(page, 'PUT', '/api/v1/me/consents', {
    purpose: 'voice_processing',
    granted: false,
  })
  expect(consent.status).toBe(200)
}

async function turnCount(page: Page): Promise<number> {
  const id = new URL(page.url()).pathname.split('/').pop()
  const got = await api(page, 'GET', `/api/v1/voice/conversations/${id}`)
  expect(got.status).toBe(200)
  return (got.json as { turns: unknown[] }).turns.length
}

test.use({
  // the full Chromium build: the default headless shell has no media capture (NotSupportedError)
  channel: 'chromium',
  viewport: { width: 360, height: 740 },
  launchOptions: { args: ['--use-fake-device-for-media-stream'] },
})

test.beforeEach(async ({ page, browserName }) => {
  test.skip(browserName !== 'chromium', 'fake microphone capture is a Chromium feature')
  await page.route('**/*', async (route) => {
    if (route.request().resourceType() !== 'document') return route.continue()
    const response = await route.fetch()
    await route.fulfill({
      response,
      headers: { ...response.headers(), 'content-security-policy': CSP },
    })
  })
})

for (const locale of ['bn', 'en'] as const) {
  test.describe(`voice journeys (${locale})`, () => {
    test(`1. speech + photo -> question -> answer -> advice with sources`, async ({
      page,
      context,
      cspViolations,
    }) => {
      const { v, fill, sources } = s(locale)
      const scanId = seedScan()
      await context.grantPermissions(['microphone'])
      await start(page, locale)
      await page.goto(`/app/ask?scan=${scanId}`)
      await expect(page.locator('html')).toHaveAttribute('lang', locale)
      await expect(page.getByText(v.withPhoto)).toBeVisible()

      await page.getByRole('button', { name: v.mic.start }).click()
      await page.getByRole('dialog').getByRole('button', { name: v.consent.agree }).click()
      await expect(page.getByRole('button', { name: v.mic.stop })).toBeVisible()
      await page.waitForTimeout(1500) // > the 0.5 s minimum
      await page.getByRole('button', { name: v.mic.stop }).click()

      await expect(page.getByText(v.turn.said)).toBeVisible({
        timeout: 20_000,
      })
      await expect(page.getByText(FAKE_TRANSCRIPT)).toBeVisible()
      await expect(page.getByText(v.question.title)).toBeVisible({
        timeout: 20_000,
      })
      await page.getByRole('button', { name: SMALL_ROUND[locale] }).click()

      await expect(page.getByText(fill(v.advice.answer, { name: BROWN_SPOT[locale] }))).toBeVisible(
        {
          timeout: 20_000,
        },
      )
      await expect(page.getByText(sources, { exact: true }).first()).toBeVisible()
      expect(await turnCount(page)).toBe(2)
      expect(cspViolations).toEqual([])
    })

    test(`2. text only, no photo -> question -> answer -> advice`, async ({
      page,
      cspViolations,
    }) => {
      const { v, fill, sources } = s(locale)
      await start(page, locale)
      await page.goto('/app')
      await page.getByRole('link', { name: v.entry }).click()
      await page.getByLabel(v.text.label).fill('পাতায় দাগ পড়েছে')
      await page.getByRole('button', { name: v.text.send }).click()
      await expect(page.getByText(v.turn.typed)).toBeVisible({
        timeout: 20_000,
      })
      await expect(page.getByText('পাতায় দাগ পড়েছে')).toBeVisible()
      // no model locally: the curated bank question decides, never a guess from the words alone
      await expect(page.getByText(v.question.title)).toBeVisible({ timeout: 20_000 })
      await page.getByRole('button', { name: SMALL_ROUND[locale] }).click()
      await expect(page.getByText(fill(v.advice.answer, { name: BROWN_SPOT[locale] }))).toBeVisible(
        { timeout: 20_000 },
      )
      await expect(page.getByText(sources, { exact: true }).first()).toBeVisible()
      expect(await turnCount(page)).toBe(2)
      expect(cspViolations).toEqual([])
    })

    test(`3. offline send -> back online + reload -> exactly one turn`, async ({
      page,
      context,
      cspViolations,
    }) => {
      const { v } = s(locale)
      await start(page, locale)
      await page.goto('/app/ask')
      await page.getByLabel(v.text.label).fill('পাতায় দাগ পড়েছে')
      await page.getByRole('button', { name: v.text.send }).click()
      await expect(page.getByText(v.question.title)).toBeVisible({ timeout: 20_000 })
      expect(await turnCount(page)).toBe(1)

      await context.setOffline(true)
      await page.getByLabel(v.text.label).fill('গাছের গোড়া পচে যাচ্ছে')
      await page.getByRole('button', { name: v.text.send }).click()
      await expect(page.getByText(v.turn.queuedOffline)).toBeVisible()

      // the old page flushes on "online" while the reloaded page flushes on start: same key, one turn
      await context.setOffline(false)
      await page.reload()
      await expect(page.getByText('গাছের গোড়া পচে যাচ্ছে')).toBeVisible({
        timeout: 20_000,
      })
      await expect.poll(() => turnCount(page), { timeout: 20_000 }).toBe(2)
      await page.waitForTimeout(3000) // a late duplicate would show up here
      expect(await turnCount(page)).toBe(2)
      expect(await page.evaluate(() => navigator.onLine)).toBe(true)
      expect(cspViolations).toEqual([])
    })

    test(`4. microphone denied -> text path`, async ({ page, cspViolations }) => {
      const { v } = s(locale)
      await start(page, locale) // no microphone permission granted in this context
      await page.goto('/app/ask')
      await page.getByRole('button', { name: v.mic.start }).click()
      await page.getByRole('dialog').getByRole('button', { name: v.consent.agree }).click()
      await expect(page.getByText(v.mic.denied)).toBeVisible({
        timeout: 10_000,
      })
      await expect(page.getByLabel(v.text.label)).toBeFocused()
      await page.keyboard.type('পাতায় দাগ পড়েছে')
      await page.getByRole('button', { name: v.text.send }).click()
      await expect(page.getByText(v.turn.typed)).toBeVisible({
        timeout: 20_000,
      })
      expect(cspViolations).toEqual([])
    })

    test(`5. escalation -> officer card`, async ({ page, cspViolations }) => {
      const { v } = s(locale)
      await start(page, locale)
      await page.goto('/app/ask')
      await page.getByLabel(v.text.label).fill('পুরো জমি মরে যাচ্ছে')
      await page.getByRole('button', { name: v.text.send }).click()
      await expect(page.getByText(v.escalate.title)).toBeVisible({
        timeout: 20_000,
      })
      // the hand-over wording is the server's own (escalation.message_bn / message_en)
      const id = new URL(page.url()).pathname.split('/').pop()
      const conv = (await api(page, 'GET', `/api/v1/voice/conversations/${id}`)).json as {
        turns: { escalation: { reason: string; message_bn: string; message_en: string } }[]
      }
      const handOver = conv.turns[0]!.escalation
      expect(handOver.reason).toBe('risk_words')
      await expect(
        page.getByText(locale === 'bn' ? handOver.message_bn : handOver.message_en),
      ).toBeVisible()
      await expect(page.getByText(v.help.title)).toBeVisible()
      // no verified number is configured: no tel: link may appear (D5 is still open)
      await expect(page.getByText(v.help.noNumber)).toBeVisible()
      expect(await page.locator('a[href^="tel:"]').count()).toBe(0)
      expect(cspViolations).toEqual([])
    })
  })
}
