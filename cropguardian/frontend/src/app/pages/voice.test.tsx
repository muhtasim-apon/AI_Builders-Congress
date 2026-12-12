import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { axe } from 'vitest-axe'
import { problem, server, signedIn } from '../../../tests/msw'
import { bnText, renderApp } from '../../../tests/render'
import { voiceApi, type VoiceTurn } from '../../features/voice/api'
import { ApiError } from '../../lib/api'

// The microphone is controlled per test: recording itself needs Web Audio, which jsdom lacks.
const mic = vi.hoisted(() => ({
  supported: true,
  next: null as null | (() => Promise<Blob>),
}))
vi.mock('../../features/voice/recorder', async (orig) => {
  const real = await orig<typeof import('../../features/voice/recorder')>()
  return {
    ...real,
    micSupported: () => mic.supported,
    startRecording: vi.fn(async () => {
      const wav = new Blob(['RIFF'], { type: 'audio/wav' })
      const done = mic.next ? mic.next() : Promise.resolve(wav)
      return { done, stop: () => undefined, cancel: () => undefined }
    }),
  }
})

const CONV = '11111111-1111-4111-8111-111111111111'
const CONFIG = {
  mode: 'live',
  enabled: true,
  server_stt: true,
  max_seconds: 30,
  max_audio_kb: 1024,
  retention_days: 30,
  consent_granted: true,
}
const CONSENT = {
  purpose: 'voice_processing',
  version: 'voice-v1',
  title: { bn: 'কথা বলে প্রশ্ন করা', en: 'Asking by voice' },
  body: { bn: 'আপনার কথা লেখায় বদলাতে বাইরের সেবায় যাবে।', en: 'Your voice goes out.' },
  granted: false,
}
const QUESTION = {
  id: 'spot_shape',
  text: { bn: 'দাগগুলো কেমন?', en: 'What do the spots look like?' },
  options: [
    { id: 'small_round', text: { bn: 'ছোট গোল দাগ', en: 'Small round spots' } },
    { id: 'eye_shaped_grey', text: { bn: 'চোখের মতো লম্বাটে', en: 'Eye-shaped' } },
    { id: 'dont_know', text: { bn: 'জানি না', en: "I don't know" } },
  ],
}
const ADVICE = {
  summary_bn: 'এটি বাদামি দাগ রোগ হতে পারে।',
  steps_bn: ['জমিতে পটাশ সার দিন।'],
  chemical: null,
  safety_bn: 'কৃষি অফিসের সাথে কথা বলুন।',
  citations: ['bs-1'],
}

function turn(over: Partial<VoiceTurn> = {}): VoiceTurn {
  return {
    id: crypto.randomUUID(),
    conversation_id: CONV,
    status: 'done',
    input_kind: 'text',
    answer_option_id: null,
    transcript: 'পাতায় দাগ পড়েছে',
    action: 'ask',
    reply: { action: 'ask', reason: 'words_only', question: QUESTION },
    citations: [],
    error_code: null,
    created_at: '2026-12-13T10:00:00Z',
    reviewed_by_agronomist: false,
    synthetic: false,
    ...over,
  }
}

/** A tiny in-memory voice server: POST /voice/turns answers with the next scripted turn. */
function voiceServer(opts: { config?: object; script?: VoiceTurn[]; turns?: VoiceTurn[] } = {}) {
  const turns: VoiceTurn[] = [...(opts.turns ?? [])]
  const script = [...(opts.script ?? [])]
  const sent: { form: Record<string, string>; key: string | null }[] = []
  let consentGranted = false
  server.use(
    http.get('*/api/v1/auth/state', () => HttpResponse.json(signedIn('FARMER', 'app'))),
    http.get('*/api/v1/voice/config', () =>
      HttpResponse.json({ ...CONFIG, consent_granted: consentGranted, ...opts.config }),
    ),
    http.get('*/api/v1/voice/consent', () => HttpResponse.json(CONSENT)),
    http.put('*/api/v1/voice/consent', async ({ request }) => {
      consentGranted = ((await request.json()) as { granted: boolean }).granted
      return HttpResponse.json({ ...CONSENT, granted: consentGranted })
    }),
    http.post('*/api/v1/voice/conversations', () =>
      HttpResponse.json(
        {
          id: CONV,
          status: 'open',
          region_code: 'BD-C',
          scan_id: null,
          clarify_count: 0,
          created_at: '2026-12-13T10:00:00Z',
          expires_at: '2027-01-12T10:00:00Z',
          synthetic: false,
        },
        { status: 201 },
      ),
    ),
    http.get('*/api/v1/voice/conversations/:id', () =>
      HttpResponse.json({
        id: CONV,
        status: turns.some((x) => x.action === 'escalate') ? 'escalated' : 'open',
        region_code: 'BD-C',
        scan_id: null,
        clarify_count: 0,
        created_at: '2026-12-13T10:00:00Z',
        expires_at: '2027-01-12T10:00:00Z',
        synthetic: false,
        turns,
      }),
    ),
    http.post('*/api/v1/voice/turns', async ({ request }) => {
      const form = Object.fromEntries(
        [...(await request.formData()).entries()].map(([k, v]) => [k, String(v)]),
      )
      sent.push({ form, key: request.headers.get('Idempotency-Key') })
      const next = script.shift()
      if (!next) return problem(500, 'no_script')
      if (next.error_code && next.status !== 'failed') return problem(503, next.error_code)
      turns.push(next)
      return HttpResponse.json(next, { status: 202 })
    }),
    http.get('*/api/v1/voice/turns/:id', ({ params }) =>
      HttpResponse.json(turns.find((x) => x.id === params.id) ?? turns.at(-1)),
    ),
    http.get('*/api/v1/help/contacts', () =>
      HttpResponse.json({
        region_code: 'BD-C',
        contacts: [],
        guidance: { bn: 'উপজেলা কৃষি অফিসে যান।', en: 'Visit the Upazila office.' },
      }),
    ),
    http.delete('*/api/v1/voice/conversations/:id', () => new HttpResponse(null, { status: 204 })),
  )
  return {
    sent,
    grant: () => {
      consentGranted = true
    },
  }
}

// the voice page is a lazy route chunk: the first render can take longer than the 1 s default
const READY = { timeout: 10_000 }
const micButton = () => screen.findByRole('button', { name: bnText('voice.mic.start') }, READY)
const textBox = () => screen.findByLabelText(bnText('voice.text.label'), {}, READY)

beforeEach(() => {
  mic.supported = true
  mic.next = null
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

// generous budgets: the page is a lazy chunk and axe scans are slow on a busy machine
describe('voice page', { timeout: 20_000 }, () => {
  it('typed question -> "you typed" -> bank question as buttons -> answer -> cited advice', async () => {
    const answered = turn({
      input_kind: 'answer',
      transcript: null,
      answer_option_id: 'small_round',
      action: 'advise',
      reply: {
        action: 'advise',
        reason: 'answer',
        disease: 'brown_spot',
        disease_bn: 'বাদামি দাগ রোগ',
        disease_en: 'Brown spot',
        basis: 'answer',
        advice: ADVICE,
        advice_source: 'static_card',
      },
      citations: [
        {
          id: 'bs-1',
          source_id: 's',
          title: 'BRRI',
          publisher: 'Bangladesh Rice Research Institute',
          url: 'https://brri.gov.bd/x',
          page: 2,
          excerpt: 'পটাশ',
        },
      ],
    })
    const api = voiceServer({ script: [turn(), answered] })
    const user = userEvent.setup()
    const { container } = renderApp('/app/ask')
    await user.type(await textBox(), 'পাতায় দাগ পড়েছে')
    await user.click(screen.getByRole('button', { name: bnText('voice.text.send') }))
    expect(await screen.findByText(bnText('voice.turn.typed'))).toBeInTheDocument()
    expect(await screen.findByText('দাগগুলো কেমন?')).toBeInTheDocument()
    await waitFor(() => expect(screen.getByTestId('location').textContent).toBe(`/app/ask/${CONV}`))
    expect(await axe(container)).toHaveNoViolations()

    await user.click(screen.getByRole('button', { name: 'ছোট গোল দাগ' }))
    expect(await screen.findByText(ADVICE.summary_bn)).toBeInTheDocument()
    expect(screen.getByText(bnText('voice.turn.answered'))).toBeInTheDocument()
    expect(screen.getByText(bnText('cg.result.fromSource'))).toBeInTheDocument()
    expect(screen.getByText('BRRI')).toBeInTheDocument()
    expect(api.sent.map((s) => s.form.answer_option_id ?? s.form.text)).toEqual([
      'পাতায় দাগ পড়েছে',
      'small_round',
    ])
    expect(new Set(api.sent.map((s) => s.key)).size).toBe(2) // one Idempotency-Key per turn
    expect(await axe(container)).toHaveNoViolations()
  })

  it('polls a queued turn until it is done', async () => {
    const id = '22222222-2222-4222-8222-222222222222'
    let polls = 0
    voiceServer({ script: [turn({ id, status: 'queued', action: null, reply: null })] })
    server.use(
      http.get('*/api/v1/voice/turns/:id', () => {
        polls += 1
        return HttpResponse.json(
          polls < 2 ? turn({ id, status: 'processing', action: null, reply: null }) : turn({ id }),
        )
      }),
    )
    const user = userEvent.setup()
    renderApp('/app/ask')
    await user.type(await textBox(), 'দাগ')
    await user.click(screen.getByRole('button', { name: bnText('voice.text.send') }))
    expect(await screen.findByText(bnText('voice.turn.thinking'))).toBeInTheDocument()
    await waitFor(() => expect(polls).toBeGreaterThanOrEqual(2), { timeout: 6000 })
    await waitFor(() => expect(screen.queryByText(bnText('voice.turn.thinking'))).toBeNull(), {
      timeout: 6000,
    })
  })

  it('asks for voice consent before the first recording; "not now" leads to typing', async () => {
    voiceServer({ script: [] })
    const user = userEvent.setup()
    renderApp('/app/ask')
    await user.click(await micButton())
    const sheet = await screen.findByRole('dialog')
    expect(within(sheet).getByText(CONSENT.body.bn)).toBeInTheDocument()
    await user.click(within(sheet).getByRole('button', { name: bnText('voice.consent.later') }))
    await waitFor(() => expect(screen.getByLabelText(bnText('voice.text.label'))).toHaveFocus())
  })

  it('records after consent and shows "you said" with the retry hint', async () => {
    // multipart with a Blob cannot round-trip through jsdom + MSW; the upload itself is covered by
    // the backend API tests, so the page talks to a stubbed sendTurn here
    const heard = turn({ input_kind: 'audio', transcript: 'ধানের পাতায় দাগ' })
    voiceServer({ turns: [heard] })
    const send = vi.spyOn(voiceApi, 'sendTurn').mockResolvedValue(heard)
    const user = userEvent.setup()
    renderApp('/app/ask')
    await user.click(await micButton())
    await user.click(await screen.findByRole('button', { name: bnText('voice.consent.agree') }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    // agreeing starts the recording the farmer asked for: no second tap
    expect(await screen.findByText(bnText('voice.turn.said'))).toBeInTheDocument()
    expect(screen.getByText(bnText('voice.turn.heardWrong'))).toBeInTheDocument()
    expect(send).toHaveBeenCalledTimes(1)
    const input = send.mock.calls[0]?.[0]
    expect(input?.audio).toBeInstanceOf(Blob)
    expect(input?.key).toMatch(/^[a-f0-9]{32}$/)
  })

  it('microphone denied: explains, and the text box takes over', async () => {
    const api = voiceServer({ script: [] })
    api.grant()
    const { RecorderError } = await import('../../features/voice/recorder')
    mic.next = () => Promise.reject(new RecorderError('denied'))
    const user = userEvent.setup()
    renderApp('/app/ask')
    await user.click(await micButton())
    expect(await screen.findByText(bnText('voice.mic.denied'))).toBeInTheDocument()
    expect(screen.getByText(bnText('voice.mic.deniedHint'))).toBeInTheDocument()
    expect(screen.getByLabelText(bnText('voice.text.label'))).toHaveFocus()
    expect(api.sent).toHaveLength(0)
  })

  it('no recorder and no browser speech: says so instead of failing silently', async () => {
    voiceServer({ script: [] }).grant()
    mic.supported = false
    const user = userEvent.setup()
    renderApp('/app/ask')
    await user.click(await micButton())
    expect(await screen.findByText(bnText('voice.mic.unsupported'))).toBeInTheDocument()
  })

  it('STT unavailable: a clear message, never a crash', async () => {
    voiceServer({ script: [] }).grant()
    vi.spyOn(voiceApi, 'sendTurn').mockRejectedValue(new ApiError(503, 'stt_unavailable'))
    const user = userEvent.setup()
    renderApp('/app/ask')
    await user.click(await micButton())
    expect(await screen.findByText(bnText('voice.error.stt_unavailable'))).toBeInTheDocument()
    expect(screen.getByLabelText(bnText('voice.text.label'))).toBeEnabled()
  })

  it('escalation shows the reason, office guidance, no unverified number, and a share preview', async () => {
    voiceServer({
      script: [
        turn({
          transcript: 'আমার ছেলে বিষ খেয়ে ফেলেছে',
          action: 'escalate',
          reply: { action: 'escalate', reason: 'health_emergency' },
        }),
      ],
    })
    const user = userEvent.setup()
    const { container } = renderApp('/app/ask')
    await user.type(await textBox(), 'বিষ খেয়ে ফেলেছে')
    await user.click(screen.getByRole('button', { name: bnText('voice.text.send') }))
    expect(await screen.findByText(bnText('voice.escalate.health_emergency'))).toBeInTheDocument()
    expect(await screen.findByText('উপজেলা কৃষি অফিসে যান।')).toBeInTheDocument()
    expect(screen.getByText(bnText('voice.help.noNumber'))).toBeInTheDocument()
    expect(container.querySelector('a[href^="tel:"]')).toBeNull()
    expect(
      await screen.findByRole('link', { name: bnText('voice.newQuestion') }),
    ).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: bnText('voice.help.share') }))
    const preview = await screen.findByRole('dialog')
    expect(within(preview).getByText(bnText('voice.help.previewNote'))).toBeInTheDocument()
    expect(preview.textContent).not.toContain('বিষ খেয়ে') // never the farmer's own words
    expect(await axe(container)).toHaveNoViolations()
  })

  it('a verified help number becomes a call button', async () => {
    voiceServer({
      script: [
        turn({ action: 'escalate', reply: { action: 'escalate', reason: 'human_requested' } }),
      ],
    })
    server.use(
      http.get('*/api/v1/help/contacts', () =>
        HttpResponse.json({
          region_code: 'BD-C',
          contacts: [
            {
              id: 'krishi_call_centre',
              kind: 'call_centre',
              phone: '16123',
              name: { bn: 'কৃষি কল সেন্টার', en: 'Krishi Call Centre' },
              hours: { bn: 'সকাল ৯টা', en: '9 am' },
            },
          ],
          guidance: { bn: 'উপজেলা কৃষি অফিসে যান।', en: 'Visit the office.' },
        }),
      ),
    )
    const user = userEvent.setup()
    renderApp('/app/ask')
    await user.type(await textBox(), 'অফিসার')
    await user.click(screen.getByRole('button', { name: bnText('voice.text.send') }))
    const call = await screen.findByRole('link', { name: /কৃষি কল সেন্টার/ })
    expect(call).toHaveAttribute('href', 'tel:16123')
  })

  it('offline: the question waits in the outbox instead of failing', async () => {
    const api = voiceServer({ script: [] })
    vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false)
    const user = userEvent.setup()
    renderApp('/app/ask')
    await user.type(await textBox(), 'দাগ')
    await user.click(screen.getByRole('button', { name: bnText('voice.text.send') }))
    // jsdom has no IndexedDB: the outbox fails soft and says the list is full
    const notes = [bnText('voice.turn.queuedOffline'), bnText('voice.turn.queueFull')]
    expect(await screen.findByText((text) => notes.includes(text))).toBeInTheDocument()
    expect(api.sent).toHaveLength(0)
  })

  it('voice switched off: says so and offers nothing to press', async () => {
    voiceServer({ config: { enabled: false, mode: 'off' } })
    renderApp('/app/ask')
    expect(await screen.findByText(bnText('voice.off'))).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: bnText('voice.mic.start') })).toBeNull()
  })

  it('delete all asks first, deletes, then goes home', async () => {
    let deleted = false
    voiceServer({ turns: [turn()] })
    server.use(
      http.delete('*/api/v1/voice/conversations/:id', () => {
        deleted = true
        return new HttpResponse(null, { status: 204 })
      }),
    )
    const user = userEvent.setup()
    renderApp(`/app/ask/${CONV}`)
    await user.click(await screen.findByRole('button', { name: bnText('voice.delete.button') }))
    const dialog = await screen.findByRole('alertdialog')
    expect(deleted).toBe(false)
    await user.click(within(dialog).getByRole('button', { name: bnText('voice.delete.confirm') }))
    await waitFor(() => expect(screen.getByTestId('location').textContent).toBe('/app'))
    expect(deleted).toBe(true)
  })

  it('a failed turn says so plainly', async () => {
    voiceServer({
      turns: [turn({ status: 'failed', action: null, reply: null, error_code: 'internal' })],
    })
    renderApp(`/app/ask/${CONV}`)
    expect(await screen.findByText(bnText('voice.error.failed'))).toBeInTheDocument()
  })
})
