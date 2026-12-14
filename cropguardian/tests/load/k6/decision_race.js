// Decision race: REVIEWERS demo reviewers (default 5) each fire several approvals of the same
// simulated draft at the same moment. Exactly one may succeed; every other answer is 409 or 429,
// never a 5xx. (5 reviewers + 1 admin stay under the 10-per-hour demo-session limit.)
import http from 'k6/http'
import { check } from 'k6'
import { Counter } from 'k6/metrics'
import { BASE_URL, demoSession, expectLimits, refuseHosted, useSession } from './lib.js'

const REVIEWERS = Math.min(Number(__ENV.REVIEWERS || 5), 8)
const won = new Counter('decision_won')
const conflict = new Counter('decision_conflict')

export const options = {
  scenarios: { race: { executor: 'per-vu-iterations', vus: REVIEWERS * 4, iterations: 1 } },
  thresholds: { decision_won: ['count==1'], http_req_failed: ['rate==0'] },
}

export function setup() {
  refuseHosted()
  const admin = demoSession('DEMO_ADMIN')
  useSession(admin)
  const r = http.post(`${BASE_URL}/api/v1/admin/simulations/S1`, JSON.stringify({}), {
    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': admin.csrf },
  })
  check(r, { 'simulation 201': (x) => x.status === 201 })
  const reviewers = Array.from({ length: REVIEWERS }, () => demoSession('DEMO_REVIEWER'))
  return { alertId: r.json('draft_ids')[0], reviewers }
}

export default function (data) {
  expectLimits()
  const me = useSession(data.reviewers[(__VU - 1) % data.reviewers.length])
  const r = http.post(
    `${BASE_URL}/api/v1/alerts/${data.alertId}/decision`,
    JSON.stringify({ decision: 'approve' }),
    { headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': me.csrf } },
  )
  check(r, { '200, 409 or 429': (x) => [200, 409, 429].includes(x.status) })
  if (r.status === 200) won.add(1)
  if (r.status === 409) conflict.add(1)
}
