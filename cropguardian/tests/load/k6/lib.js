// Shared helpers for the k6 scripts (Gantt P11; DECISIONS D-056).
// Targets a LOCAL or staging stack only: BASE_URL must not be a hosted free-tier host.
//
// Rate limits are part of the system under test and are never raised for a load run. From one
// machine the demo-session limit (10 per hour per IP) allows only a few sessions, so scripts make
// them in setup() and the virtual users share them. A 429 is an expected answer; a 5xx is not.
import http from 'k6/http'
import { check, fail, sleep } from 'k6'
import crypto from 'k6/crypto'
import encoding from 'k6/encoding'

export const BASE_URL = (__ENV.BASE_URL || 'https://localhost').replace(/\/$/, '')
// The API checks Origin on every write (CSRF, spec 16.6) exactly as for a browser; send the app's.
export const ORIGIN = (__ENV.ORIGIN || BASE_URL).replace(/\/$/, '')

const HOSTED = /(^|\.)(onrender\.com|vercel\.app)$/
export function refuseHosted() {
  const host = BASE_URL.replace(/^https?:\/\//, '').split(/[/:]/)[0]
  if (HOSTED.test(host)) fail(`refusing to load-test ${host}: use a local or staging stack`)
}

// 200-299 and 429 (rate limited) are expected; anything else counts in http_req_failed.
export function expectLimits() {
  http.setResponseCallback(http.expectedStatuses({ min: 200, max: 299 }, 409, 429))
}

// The demo endpoint needs the same proof-of-work check as the browser (it is never switched off
// for load runs). Same algorithm as backend/app/core/captcha.py solve(): find n with
// sha256(salt + n) == challenge, then post the signed fields back base64-encoded.
export function solveCaptcha() {
  const res = http.get(`${BASE_URL}/api/v1/captcha/challenge`)
  if (res.status !== 200) fail(`captcha challenge: ${res.status} (it has its own per-IP limit)`)
  const c = res.json()
  for (let n = 0; n <= c.maxnumber; n += 1) {
    if (crypto.sha256(`${c.salt}${n}`, 'hex') === c.challenge) {
      const body = {
        challenge: c.challenge,
        salt: c.salt,
        signature: c.signature,
        issued_at: c.issued_at,
        expires_at: c.expires_at,
        number: n,
      }
      sleep(2.5) // the server refuses answers sent < 2 s after issue (bot check, MIN_ELAPSED_SECONDS)
      return encoding.b64encode(JSON.stringify(body), 'std')
    }
  }
  fail('captcha: no solution')
}

// Create one demo session (demo tenant only) and return its cookies + CSRF token.
export function demoSession(role) {
  const jar = http.cookieJar()
  jar.clear(BASE_URL)
  const state = http.get(`${BASE_URL}/api/v1/auth/state`)
  const captcha = solveCaptcha()
  const r = http.post(`${BASE_URL}/api/v1/demo/session`, JSON.stringify({ role, captcha }), {
    headers: {
      'Content-Type': 'application/json',
      Origin: ORIGIN,
      'X-CSRF-Token': state.json('csrf_token'),
    },
  })
  if (!check(r, { 'demo session 201': (x) => x.status === 201 })) {
    fail(`demo session for ${role}: ${r.status} (limit is 10 per hour per IP)`)
  }
  const after = http.get(`${BASE_URL}/api/v1/auth/state`)
  const cookies = {}
  for (const [name, values] of Object.entries(jar.cookiesForURL(BASE_URL)))
    cookies[name] = values[0]
  jar.clear(BASE_URL)
  return { cookies, csrf: after.json('csrf_token') }
}

// Headers that carry a session made in setup(). The Cookie header is sent explicitly rather than
// put in the VU cookie jar: k6 resets jars between iterations, which made sessions vanish at
// random (seen as bursts of 401 in the first local run, 2026-12-14). Tests are far shorter than
// the 15 min token rotation, so a rotated cookie never needs to be picked up.
export function sessionHeaders(session, extra = {}) {
  const cookie = Object.entries(session.cookies)
    .map(([name, value]) => `${name}=${value}`)
    .join('; ')
  return { Cookie: cookie, ...extra }
}

// Headers for a write: session + JSON + Origin + CSRF token, as a browser sends them.
export function writeHeaders(session) {
  return sessionHeaders(session, {
    'Content-Type': 'application/json',
    Origin: ORIGIN,
    'X-CSRF-Token': session.csrf,
  })
}
