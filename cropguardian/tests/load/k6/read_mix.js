// Read mix: VUS virtual users (default 30) share SESSIONS demo farmers (default 3) and read
// scans, alerts, notifications, map and KB sources. Thresholds are P11 targets, not results:
// no 5xx/unexpected status above 1 %, p95 of successful reads under 800 ms.
import http from 'k6/http'
import { check, sleep } from 'k6'
import { Rate } from 'k6/metrics'
import { BASE_URL, demoSession, expectLimits, refuseHosted, useSession } from './lib.js'

const VUS = Number(__ENV.VUS || 30)
const SESSIONS = Math.min(Number(__ENV.SESSIONS || 3), 8)
const limited = new Rate('rate_limited')

export const options = {
  stages: [
    { duration: '30s', target: VUS },
    { duration: __ENV.HOLD || '2m', target: VUS },
    { duration: '15s', target: 0 },
  ],
  thresholds: {
    http_req_failed: ['rate<0.01'],
    'http_req_duration{kind:read,expected_response:true}': ['p(95)<800'],
  },
}

export function setup() {
  refuseHosted()
  return Array.from({ length: SESSIONS }, () => demoSession('DEMO_FARMER'))
}

const PATHS = [
  '/api/v1/scans',
  '/api/v1/alerts',
  '/api/v1/me/notifications',
  '/api/v1/map/summary?days=7',
  '/api/v1/kb/sources',
]

let ready = false
export default function (sessions) {
  expectLimits()
  if (!ready) {
    useSession(sessions[(__VU - 1) % sessions.length])
    ready = true
  }
  for (const path of PATHS) {
    const r = http.get(`${BASE_URL}${path}`, { tags: { kind: 'read', name: path } })
    limited.add(r.status === 429)
    check(r, { [`${path} 200 or 429`]: (x) => x.status === 200 || x.status === 429 })
  }
  sleep(2 + Math.random() * 2)
}
