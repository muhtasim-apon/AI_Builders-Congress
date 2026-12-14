// Smoke: 1 VU for 30 s on the health endpoints. Proves the stack answers before a real run.
import http from 'k6/http'
import { check, sleep } from 'k6'
import { BASE_URL, refuseHosted } from './lib.js'

export const options = {
  vus: 1,
  duration: '30s',
  thresholds: { http_req_failed: ['rate<0.01'], http_req_duration: ['p(95)<500'] },
}

export function setup() {
  refuseHosted()
}

export default function () {
  check(http.get(`${BASE_URL}/healthz`), { 'healthz 200': (r) => r.status === 200 })
  check(http.get(`${BASE_URL}/readyz`), { 'readyz 200': (r) => r.status === 200 })
  sleep(1)
}
