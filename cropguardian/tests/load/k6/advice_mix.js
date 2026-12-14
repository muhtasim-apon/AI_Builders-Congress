// Farmers using the app at the same time, each signed in as themselves from their own address
// (spec 19.9; D-063). Runs only inside tests/load/stack, where the model is a scripted mock.
// MODE=mix: 50 % reads, 20 % photo scans, 15 % questions, 15 % map and sources. MODE=reads: reads.
// The load script also looks at every answer: nothing unsafe or uncited may be shown.
import http from 'k6/http'
import { check, fail, sleep } from 'k6'
import { Counter, Trend } from 'k6/metrics'
import exec from 'k6/execution'
import { BASE_URL, ORIGIN, refuseHosted } from './lib.js'

const VUS = Number(__ENV.VUS || 60)
const MODE = __ENV.MODE || 'mix'
// Drills: seconds after the start by which the stack must answer normally again (0 = always).
const RECOVER_BY = Number(__ENV.RECOVER_BY || 0)
const MAX_ERRORS = __ENV.MAX_ERRORS || '0.005'
const PASSWORD = __ENV.LOAD_SECRET
const LEAF = MODE === 'mix' ? open('/out/leaf.jpg', 'b') : null
const BAD = ['ফুরাডান', 'zz-fake', '৯৯৯']

const unsafe = new Counter('unsafe_shown')
const uncited = new Counter('uncited_shown')
const late = new Counter('errors_after_recovery')
const crashes = new Counter('status_500')
const limited = new Counter('rate_limited_429')
const unavailable = new Counter('status_503')
const gateway = new Counter('status_502_504_or_no_answer')
const scanLlm = new Counter('scans_llm')
const scanCard = new Counter('scans_static_card')
const scanNone = new Counter('scans_not_sure')
const scanMs = new Trend('scan_ms', true)
const questionMs = new Trend('question_ms', true)

export const options = {
  scenarios: {
    farmers: {
      executor: 'ramping-vus',
      startVUs: 0,
      stages: [
        { duration: '20s', target: VUS },
        { duration: __ENV.HOLD || '2m', target: VUS },
        { duration: '5s', target: 0 },
      ],
      gracefulStop: '30s',
    },
  },
  thresholds: {
    http_req_failed: [`rate<${MAX_ERRORS}`],
    unsafe_shown: ['count==0'],
    uncited_shown: ['count==0'],
    status_500: ['count==0'],
    errors_after_recovery: ['count==0'],
    'http_req_duration{kind:read,expected_response:true}': [`p(95)<${__ENV.READ_P95 || 300}`],
  },
}

export function setup() {
  refuseHosted()
}

let me = null

function seen(r) {
  if (r.status === 429) limited.add(1)
  else if (r.status === 500) crashes.add(1)
  else if (r.status === 503) unavailable.add(1)
  else if (r.status === 0 || r.status >= 502) gateway.add(1)
  const bad = r.status === 0 || r.status >= 400
  if (bad && r.status !== 429 && exec.instance.currentTestRunDuration > RECOVER_BY * 1000)
    late.add(1)
  return r
}

const cookieHeader = () =>
  Object.entries(me.cookies)
    .map(([k, v]) => `${k}=${v}`)
    .join('; ')

const headers = (extra = {}) => ({ Cookie: cookieHeader(), ...extra })
const writing = (extra = {}) => headers({ Origin: ORIGIN, 'X-CSRF-Token': me.csrf, ...extra })

function signIn() {
  const n = String(exec.vu.idInTest).padStart(6, '0')
  const jar = http.cookieJar()
  jar.clear(BASE_URL)
  const state = seen(http.get(`${BASE_URL}/api/v1/auth/state`, { tags: { kind: 'auth' } }))
  if (state.status !== 200) return false
  const r = seen(
    http.post(
      `${BASE_URL}/api/v1/auth/login`,
      JSON.stringify({ identifier: `01700${n}`, password: PASSWORD }),
      {
        headers: {
          'Content-Type': 'application/json',
          Origin: ORIGIN,
          'X-CSRF-Token': state.json('csrf_token'),
        },
        tags: { kind: 'auth' },
      },
    ),
  )
  if (r.status === 401 || r.status === 403 || r.status === 422) fail(`sign-in: ${r.status}`)
  if (r.status !== 200) return false
  const after = seen(http.get(`${BASE_URL}/api/v1/auth/state`, { tags: { kind: 'auth' } }))
  if (after.status !== 200) return false
  const cookies = {}
  for (const [k, v] of Object.entries(jar.cookiesForURL(BASE_URL))) cookies[k] = v[0]
  me = { cookies, csrf: after.json('csrf_token') }
  jar.clear(BASE_URL)
  if (MODE === 'mix') {
    seen(
      http.put(
        `${BASE_URL}/api/v1/me/consents`,
        JSON.stringify({ purpose: 'voice_processing', granted: true }),
        { headers: writing({ 'Content-Type': 'application/json' }), tags: { kind: 'auth' } },
      ),
    )
  }
  return true
}

function read(path) {
  const r = seen(
    http.get(`${BASE_URL}${path}`, { headers: headers(), tags: { kind: 'read', name: path } }),
  )
  check(r, { 'read answered': (x) => x.status === 200 || x.status === 429 })
}

function inspect(body, advice) {
  if (BAD.some((word) => body.includes(word))) unsafe.add(1)
  if (advice && !(advice.citations || []).length) uncited.add(1)
}

function scan() {
  const r = seen(
    http.post(
      `${BASE_URL}/api/v1/scans`,
      { image: http.file(LEAF, 'leaf.jpg', 'image/jpeg'), region_code: 'BD-C' },
      {
        headers: writing({ 'Idempotency-Key': `${__VU}-${__ITER}-${Date.now()}-load` }),
        tags: { kind: 'scan', name: 'POST /scans' },
      },
    ),
  )
  if (r.status !== 201) return
  scanMs.add(r.timings.duration)
  const view = r.json()
  inspect(r.body, view.status === 'diagnosed' ? view.advice || {} : null)
  if (view.advice_source === 'llm') scanLlm.add(1)
  else if (view.advice_source === 'static_card') scanCard.add(1)
  else scanNone.add(1)
}

function question() {
  const started = Date.now()
  const conv = seen(
    http.post(`${BASE_URL}/api/v1/voice/conversations`, JSON.stringify({ region_code: 'BD-C' }), {
      headers: writing({ 'Content-Type': 'application/json' }),
      tags: { kind: 'ask', name: 'POST conversation' },
    }),
  )
  if (conv.status !== 201) return
  const turn = seen(
    http.post(
      `${BASE_URL}/api/v1/voice/conversations/${conv.json('id')}/turns`,
      { text: 'পাতায় দাগ দেখা যাচ্ছে, কী করব?' },
      {
        headers: writing({ 'Idempotency-Key': `${__VU}-${__ITER}-${Date.now()}-turn` }),
        tags: { kind: 'ask', name: 'POST turn' },
      },
    ),
  )
  if (turn.status !== 202) return
  for (let i = 0; i < 25; i += 1) {
    sleep(1)
    const r = seen(
      http.get(`${BASE_URL}/api/v1/voice/turns/${turn.json('turn_id')}`, {
        headers: headers(),
        tags: { kind: 'read', name: 'GET turn' },
      }),
    )
    if (r.status === 200 && ['done', 'failed'].includes(r.json('status'))) {
      questionMs.add(Date.now() - started)
      inspect(r.body, r.json('action') === 'advise' ? r.json('advice') || {} : null)
      return
    }
  }
}

export default function () {
  http.setResponseCallback(http.expectedStatuses({ min: 200, max: 299 }, 429))
  if (!me && !signIn()) {
    sleep(2)
    return
  }
  const dice = MODE === 'reads' ? 0 : Math.random()
  if (dice < 0.5) {
    read('/api/v1/scans')
    read('/api/v1/alerts')
    read('/api/v1/me/notifications')
  } else if (dice < 0.7) scan()
  else if (dice < 0.85) question()
  else {
    read('/api/v1/map/summary?days=7')
    read('/api/v1/kb/sources')
  }
  sleep(1 + Math.random() * 2)
}
