// Shared helpers for the k6 scripts (Gantt P11; DECISIONS D-056).
// Targets a LOCAL or staging stack only: BASE_URL must not be a hosted free-tier host.
//
// Rate limits are part of the system under test and are never raised for a load run. From one
// machine the demo-session limit (10 per hour per IP) allows only a few sessions, so scripts make
// them in setup() and the virtual users share them. A 429 is an expected answer; a 5xx is not.
import http from 'k6/http'
import { check, fail } from 'k6'

export const BASE_URL = (__ENV.BASE_URL || 'https://localhost').replace(/\/$/, '')

const HOSTED = /(^|\.)(onrender\.com|vercel\.app)$/
export function refuseHosted() {
  const host = BASE_URL.replace(/^https?:\/\//, '').split(/[/:]/)[0]
  if (HOSTED.test(host)) fail(`refusing to load-test ${host}: use a local or staging stack`)
}

// 200-299 and 429 (rate limited) are expected; anything else counts in http_req_failed.
export function expectLimits() {
  http.setResponseCallback(http.expectedStatuses({ min: 200, max: 299 }, 409, 429))
}

// Create one demo session (demo tenant only) and return its cookies + CSRF token.
export function demoSession(role) {
  const jar = http.cookieJar()
  jar.clear(BASE_URL)
  const state = http.get(`${BASE_URL}/api/v1/auth/state`)
  const r = http.post(`${BASE_URL}/api/v1/demo/session`, JSON.stringify({ role }), {
    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': state.json('csrf_token') },
  })
  if (!check(r, { 'demo session 201': (x) => x.status === 201 })) {
    fail(`demo session for ${role}: ${r.status} (limit is 10 per hour per IP)`)
  }
  const after = http.get(`${BASE_URL}/api/v1/auth/state`)
  const cookies = {}
  for (const [name, values] of Object.entries(jar.cookiesForURL(BASE_URL))) cookies[name] = values[0]
  jar.clear(BASE_URL)
  return { cookies, csrf: after.json('csrf_token') }
}

// Put a session made in setup() into this VU's cookie jar.
export function useSession(session) {
  const jar = http.cookieJar()
  for (const [name, value] of Object.entries(session.cookies)) jar.set(BASE_URL, name, value)
  return session
}
