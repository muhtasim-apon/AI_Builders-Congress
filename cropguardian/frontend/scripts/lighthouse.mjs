// Lighthouse gate on the landing page (spec 15.11, 20 Phase 2 "Lighthouse thresholds").
// Runs against the served production build (nginx, E2E_BASE_URL, default https://localhost) in
// mobile and desktop modes; exit 1 when any category is under its threshold. Writes a summary to
// ../runs/lighthouse/landing.json. Chrome: CHROME_PATH, else Playwright's Chromium.
import { mkdirSync, readdirSync, writeFileSync, existsSync } from 'node:fs'
import { homedir } from 'node:os'
import { join, resolve } from 'node:path'
import * as chromeLauncher from 'chrome-launcher'
import lighthouse from 'lighthouse'
import desktopConfig from 'lighthouse/core/config/desktop-config.js'

export const THRESHOLDS = {
  mobile: { performance: 80, accessibility: 95, 'best-practices': 95, seo: 90 },
  desktop: { performance: 90, accessibility: 95, 'best-practices': 95, seo: 90 },
}

function chromePath() {
  if (process.env.CHROME_PATH) return process.env.CHROME_PATH
  const cache = join(homedir(), '.cache', 'ms-playwright')
  const dirs = existsSync(cache) ? readdirSync(cache).filter((d) => /^chromium-\d+$/.test(d)) : []
  for (const d of dirs.sort().reverse()) {
    for (const sub of ['chrome-linux64/chrome', 'chrome-linux/chrome', 'chrome-win64/chrome.exe']) {
      const p = join(cache, d, sub)
      if (existsSync(p)) return p
    }
  }
  return undefined // chrome-launcher then looks for an installed Chrome
}

const url = (process.env.E2E_BASE_URL ?? 'https://localhost').replace(/\/$/, '') + '/'
const chrome = await chromeLauncher.launch({
  chromePath: chromePath(),
  // local dev certificate (self-signed or mkcert); the hosted site has a real certificate
  chromeFlags: ['--headless=new', '--no-sandbox', '--ignore-certificate-errors'],
})
const summary = { url, at: new Date().toISOString(), runs: {} }
let failed = false
try {
  for (const formFactor of ['mobile', 'desktop']) {
    const config = formFactor === 'desktop' ? desktopConfig : undefined
    const result = await lighthouse(
      url,
      { port: chrome.port, output: 'json', logLevel: 'error' },
      config,
    )
    const lhr = result.lhr
    const scores = Object.fromEntries(
      Object.entries(lhr.categories).map(([k, c]) => [k, Math.round((c.score ?? 0) * 100)]),
    )
    const problems = Object.entries(THRESHOLDS[formFactor])
      .filter(([k, min]) => (scores[k] ?? 0) < min)
      .map(([k, min]) => `${k} ${scores[k]} < ${min}`)
    summary.runs[formFactor] = {
      scores,
      lcp_ms: Math.round(lhr.audits['largest-contentful-paint']?.numericValue ?? 0),
      cls: Number((lhr.audits['cumulative-layout-shift']?.numericValue ?? 0).toFixed(3)),
      problems,
    }
    console.log(`${problems.length ? 'FAIL' : 'ok  '} ${formFactor}: ${JSON.stringify(scores)}`)
    for (const p of problems) console.log(`     ${p}`)
    if (problems.length) failed = true
  }
} finally {
  await chrome.kill()
}
const out = resolve(process.cwd(), '..', 'runs', 'lighthouse')
mkdirSync(out, { recursive: true })
writeFileSync(join(out, 'landing.json'), JSON.stringify(summary, null, 2) + '\n')
process.exit(failed ? 1 : 0)
