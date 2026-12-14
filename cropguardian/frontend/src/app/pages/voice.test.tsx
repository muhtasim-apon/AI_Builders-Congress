import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { axe } from 'vitest-axe'
import { problem, server, signedIn } from '../../../tests/msw'
import { bnText, renderApp } from '../../../tests/render'
import { voiceApi, type ApiTurn } from '../../features/voice/api'
import { ApiError } from '../../lib/api'
import { voiceOutbox } from '../../lib/outbox'
import { getPrefs, setPrefs } from '../../lib/uiPrefs'

// The microphone is controlled per test: jsdom has no MediaRecorder.
const mic = vi.hoisted(() => ({
  supported: true,
  next: null as null | (() => Promise<Blob[]>),
}))
vi.mock('../../features/voice/recorder', async (orig) => {
  const real = await orig<typeof import('../../features/voice/recorder')>()
  return {
    ...real,
    micSupported: () => mic.supported,
    startRecording: vi.fn(async () => {
      const webm = new Blob(['opus'], { type: 'audio/webm' })
      const done = mic.next ? mic.next() : Promise.resolve([webm])
      return { done, stop: () => undefined, cancel: () => undefined }
    }),
  }
})
// jsdom cannot decode images: the photo is passed through as picked
vi.mock('../../features/scans/api', async (orig) => {
  const real = await orig<typeof import('../../features/scans/api')>()
  return { ...real, compressPhoto: vi.fn(async (file: File) => file) }
})

const CONV = '11111111-1111-4111-8111-111111111111'
const STATUS = {
  mode: 'live',
  stt: 'sarvam',
  max_seconds: 30,
  max_audio_bytes: 1_048_576,
  audio_types: ['audio/webm', 'audio/ogg', 'audio/mp4', 'audio/wav'],
  consent_granted: true,
  retention_days: 30,
}
const CONSENT = {
  purpose: 'voice_processing',
  required: false,
  version: 'consent-v2',
  title: { bn: 'কথা বলে প্রশ্ন করা', en: 'Asking by voice' },
  body: { bn: 'আপনার কথা লেখায় বদলাতে বাইরের সেবায় যাবে।', en: 'Your voice goes out.' },
  granted: false,
  granted_version: null,
}
const QUESTION = {
  id: 'spot_shape',
  text_bn: 'দাগগুলো কেমন?',
  text_en: 'What do the spots look like?',
  options: [
    { id: 'spot_shape.round_brown', text_bn: 'ছোট গোল দাগ', text_en: 'Small round spots' },
    { id: 'spot_shape.eye_grey', text_bn: 'চোখের মতো লম্বাটে', text_en: 'Eye-shaped' },
    { id: 'spot_shape.unknown', text_bn: 'জানি না', text_en: "I don't know" },
  ],
}
const ADVICE = {
  summary_bn: 'এটি বাদামি দাগ রোগ হতে পারে।',
  steps_bn: ['জমিতে পটাশ সার দিন।'],
  chemical: null,
  safety_bn: 'কৃষি অফিসের সাথে কথা বলুন।',
  citations: ['bs-1'],
}
const NO_HELP = {
  region: 'BD-C',
  call_centre: null,
  office_guidance_bn: 'উপজেলা কৃষি অফিসে যান।',
  office_guidance_en: 'Visit the Upazila office.',
}

function turn(over: Partial<ApiTurn> = {}): ApiTurn {
  return {
    id: crypto.randomUUID(),
    conversation_id: CONV,
    seq: 1,
    status: 'done',
    input: 'text',
    transcript: 'পাতায় দাগ পড়েছে',
    action: 'ask',
    question: QUESTION,
    diagnosis: null,
    advice: null,
    advice_source: null,
    citations: [],
    escalation: null,
    error_code: null,
    reviewed_by_agronomist: false,
    created_at: '2026-12-13T10:00:00Z',
    synthetic: false,
    ...over,
  }
}

const escalation = (reason: string, bn: string) => ({
  reason,
  message_bn: bn,
  message_en: 'Talk to an officer.',
})

interface Sent {
  form: Record<string, string>
  files: Record<string, string>
  key: string | null
}

/** A tiny in-memory voice server: each POST .../turns answers with the next scripted turn. */
function voiceServer(opts: { status?: object; script?: ApiTurn[]; turns?: ApiTurn[] } = {}) {
  const turns: ApiTurn[] = [...(opts.turns ?? [])]
  const script = [...(opts.script ?? [])]
  const sent: Sent[] = []
  let consentGranted = false
  const conversation = () => ({
    id: CONV,
    status: turns.some((x) => x.action === 'escalate') ? 'escalated' : 'open',
    region_code: 'BD-C',
    scan_id: null,
    clarify_count: 0,
    created_at: '2026-12-13T10:00:00Z',
    expires_at: '2027-01-12T10:00:00Z',
    synthetic: false,
  })
  server.use(
    http.get('*/api/v1/auth/state', () => HttpResponse.json(signedIn('FARMER', 'app'))),
    http.get('*/api/v1/voice/status', () =>
      HttpResponse.json({ ...STATUS, consent_granted: consentGranted, ...opts.status }),
    ),
    http.get('*/api/v1/me/consents', () =>
      HttpResponse.json({ consents: [{ ...CONSENT, granted: consentGranted }] }),
    ),
    http.put('*/api/v1/me/consents', async ({ request }) => {
      const body = (await request.json()) as { purpose: string; granted: boolean }
      if (body.purpose !== 'voice_processing') return problem(422, 'validation_error')
      consentGranted = body.granted
      return HttpResponse.json({ consents: [{ ...CONSENT, granted: consentGranted }] })
    }),
    http.post('*/api/v1/voice/conversations', () =>
      HttpResponse.json(conversation(), { status: 201 }),
    ),
    http.get('*/api/v1/voice/conversations/:id', () =>
      HttpResponse.json({ ...conversation(), turns }),
    ),
    http.post('*/api/v1/voice/conversations/:id/turns', async ({ request }) => {
      const form: Record<string, string> = {}
      const files: Record<string, string> = {}
      for (const [k, v] of (await request.formData()).entries()) {
        if (typeof v === 'string') form[k] = v
        else files[k] = v.name
      }
      sent.push({ form, files, key: request.headers.get('Idempotency-Key') })
      const next = script.shift()
      if (!next) return problem(500, 'no_script')
      turns.push(next)
      return HttpResponse.json({ turn_id: next.id, status: 'queued' }, { status: 202 })
    }),
    http.get('*/api/v1/voice/turns/:id', ({ params }) =>
      HttpResponse.json(turns.find((x) => x.id === params.id) ?? turns.at(-1)),
    ),
    http.get('*/api/v1/help/contacts', () => HttpResponse.json(NO_HELP)),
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
      seq: 2,
      input: 'answer',
      transcript: 'ছোট গোল দাগ', // the server echoes the tapped option's Bangla text
      action: 'advise',
      question: null,
      disease: { code: 'brown_spot', bn: 'বাদামি দাগ রোগ', en: 'Brown spot' },
      advice: ADVICE,
      advice_source: 'static_card',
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
    expect(
      screen.getByText(bnText('voice.advice.answer').replace('{{name}}', 'বাদামি দাগ রোগ')),
    ).toBeInTheDocument()
    // no photo in this conversation: never claim the AI looked at one
    expect(screen.getByText(bnText('voice.advice.aiNoteWords'))).toBeInTheDocument()
    expect(screen.queryByText(bnText('cg.result.aiNote'))).not.toBeInTheDocument()
    expect(screen.getByText(bnText('cg.result.fromSource'))).toBeInTheDocument()
    expect(screen.getByText('BRRI')).toBeInTheDocument()
    expect(api.sent.map((s) => s.form.answer_option_id ?? s.form.text)).toEqual([
      'পাতায় দাগ পড়েছে',
      'spot_shape.round_brown',
    ])
    expect(new Set(api.sent.map((s) => s.key)).size).toBe(2) // one Idempotency-Key per turn
    expect(await axe(container)).toHaveNoViolations()
  })

  it('shows three different example questions drawn from the per-disease pool', async () => {
    voiceServer({ script: [] })
    renderApp('/app/ask')
    await textBox()
    const pool = [...'abcdefghi'].map((k) => bnText(`voice.examples.${k}`))
    expect(new Set(pool).size).toBe(9)
    const shown = pool.filter((label) => screen.queryByText(label))
    expect(shown).toHaveLength(3)
  })

  it('polls a queued turn through "transcribed" until it is done', async () => {
    const id = '22222222-2222-4222-8222-222222222222'
    let polls = 0
    voiceServer({ script: [turn({ id, status: 'queued', action: null, question: null })] })
    server.use(
      http.get('*/api/v1/voice/turns/:id', () => {
        polls += 1
        return HttpResponse.json(
          polls < 2
            ? turn({ id, status: 'transcribed', action: null, question: null })
            : turn({ id }),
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

  it('a granted voice consent can be withdrawn on the page; the next tap asks again', async () => {
    voiceServer({ script: [], status: { consent_granted: true } })
    const user = userEvent.setup()
    renderApp('/app/ask')
    expect(await screen.findByText(bnText('voice.consent.granted'))).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: bnText('voice.consent.withdraw') }))
    await waitFor(() => expect(screen.queryByText(bnText('voice.consent.granted'))).toBeNull())
    await user.click(await micButton())
    const sheet = await screen.findByRole('dialog')
    expect(within(sheet).getByText(CONSENT.body.bn)).toBeInTheDocument()
  })

  it('records after consent and uploads the phone recording as it is', async () => {
    // multipart with a Blob cannot round-trip through jsdom + MSW; the upload itself is covered by
    // the backend API tests, so the page talks to a stubbed sendTurn here
    const heard = turn({ input: 'audio', transcript: 'ধানের পাতায় দাগ' })
    voiceServer({ turns: [heard] })
    const send = vi
      .spyOn(voiceApi, 'sendTurn')
      .mockResolvedValue({ turn_id: heard.id, status: 'queued' })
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
    const pieces = Array.isArray(input?.audio) ? input.audio : []
    expect(pieces.map((p) => p.type)).toEqual(['audio/webm']) // no WAV conversion on the phone
    expect(input?.key).toMatch(/^[a-f0-9]{32}$/)
  })

  it('a leaf photo goes with the next question, then is cleared', async () => {
    const unclear = turn({
      action: 'not_sure',
      question: null,
      diagnosis: {
        scan_id: null,
        status: 'not_sure',
        disease: null,
        disease_bn: null,
        disease_en: null,
        confidence_band: null,
        reason: 'poor_image',
      },
    })
    voiceServer({ turns: [unclear] })
    // a Blob in multipart cannot round-trip through jsdom + MSW (see the recording test)
    const send = vi
      .spyOn(voiceApi, 'sendTurn')
      .mockResolvedValue({ turn_id: unclear.id, status: 'queued' })
    const user = userEvent.setup()
    renderApp('/app/ask')
    await textBox()
    const file = new File(['jpeg'], 'leaf.jpg', { type: 'image/jpeg' })
    await user.upload(screen.getByLabelText(bnText('voice.photo.add')), file)
    expect(await screen.findByText(bnText('voice.photo.added'))).toBeInTheDocument()
    await user.type(await textBox(), 'পাতায় দাগ')
    await user.click(screen.getByRole('button', { name: bnText('voice.text.send') }))
    expect(await screen.findByText(bnText('voice.notSure.poor_image'))).toBeInTheDocument()
    expect(send.mock.calls[0]?.[0]).toMatchObject({ text: 'পাতায় দাগ', image: file })
    expect(screen.queryByText(bnText('voice.photo.added'))).toBeNull()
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

  it('an upload refused by the server: a clear message, never a crash', async () => {
    voiceServer({ script: [] }).grant()
    vi.spyOn(voiceApi, 'sendTurn').mockRejectedValue(new ApiError(413, 'audio_too_large'))
    const user = userEvent.setup()
    renderApp('/app/ask')
    await user.click(await micButton())
    expect(await screen.findByText(bnText('voice.error.audio_too_large'))).toBeInTheDocument()
    expect(screen.getByLabelText(bnText('voice.text.label'))).toBeEnabled()
  })

  it('escalation shows the server wording, office guidance, no unverified number, and a share preview', async () => {
    const message = 'আপনি যা বলছেন তা ঝুঁকির। এখনই কৃষি অফিসে যোগাযোগ করুন।'
    voiceServer({
      script: [
        turn({
          transcript: 'আমার ছেলে বিষ খেয়ে ফেলেছে',
          action: 'escalate',
          question: null,
          escalation: escalation('risk_words', message),
        }),
      ],
    })
    const user = userEvent.setup()
    const { container } = renderApp('/app/ask')
    await user.type(await textBox(), 'বিষ খেয়ে ফেলেছে')
    await user.click(screen.getByRole('button', { name: bnText('voice.text.send') }))
    expect(await screen.findByText(message)).toBeInTheDocument()
    expect(await screen.findByText(NO_HELP.office_guidance_bn)).toBeInTheDocument()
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

  describe('reading answers aloud', () => {
    let spoken: string[]
    beforeEach(() => {
      spoken = []
      setPrefs({ voiceAutoRead: true })
      class Utterance {
        text: string
        lang = ''
        rate = 1
        onend: (() => void) | null = null
        onerror: (() => void) | null = null
        constructor(text: string) {
          this.text = text
        }
      }
      vi.stubGlobal('SpeechSynthesisUtterance', Utterance)
      vi.stubGlobal('speechSynthesis', {
        speak: (u: Utterance) => spoken.push(u.text),
        cancel: vi.fn(),
      })
    })
    afterEach(() => vi.unstubAllGlobals())

    it('reads a new reply aloud in Bangla, a question with its numbered options', async () => {
      voiceServer({ script: [turn()] })
      const user = userEvent.setup()
      renderApp('/app/ask')
      expect(await screen.findByRole('switch', { name: bnText('voice.read.auto') })).toBeChecked()
      await user.type(await textBox(), 'পাতায় দাগ পড়েছে')
      await user.click(screen.getByRole('button', { name: bnText('voice.text.send') }))
      await waitFor(() => expect(spoken).toHaveLength(1))
      expect(spoken[0]).toContain('দাগগুলো কেমন?')
      expect(spoken[0]).toContain('১. ছোট গোল দাগ')
      expect(spoken[0]).toContain('৩. জানি না')
    })

    it('a phone with no Bangla voice says how to add one instead of reading in English', async () => {
      vi.stubGlobal('speechSynthesis', {
        speak: (u: { text: string }) => spoken.push(u.text),
        cancel: vi.fn(),
        getVoices: () => [{ lang: 'en-US', name: 'English' }],
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      })
      voiceServer({ script: [turn()] })
      const user = userEvent.setup()
      renderApp('/app/ask')
      expect(await screen.findByText(bnText('voice.read.noVoice'))).toBeInTheDocument()
      expect(screen.queryByRole('switch')).toBeNull()
      await user.type(await textBox(), 'পাতায় দাগ পড়েছে')
      await user.click(screen.getByRole('button', { name: bnText('voice.text.send') }))
      expect(await screen.findByText('দাগগুলো কেমন?')).toBeInTheDocument()
      expect(spoken).toHaveLength(0)
    })

    it('the switch turns it off and the phone remembers', async () => {
      voiceServer({ script: [turn()] })
      const user = userEvent.setup()
      renderApp('/app/ask')
      const toggle = await screen.findByRole('switch', { name: bnText('voice.read.auto') })
      await user.click(toggle)
      expect(toggle).not.toBeChecked()
      expect(getPrefs().voiceAutoRead).toBe(false)
      await user.type(await textBox(), 'পাতায় দাগ পড়েছে')
      await user.click(screen.getByRole('button', { name: bnText('voice.text.send') }))
      expect(await screen.findByText('দাগগুলো কেমন?')).toBeInTheDocument()
      expect(spoken).toHaveLength(0)
    })
  })

  it('an open conversation can be left for a new question at any time', async () => {
    voiceServer({ turns: [turn()] })
    const user = userEvent.setup()
    renderApp(`/app/ask/${CONV}`)
    const fresh = await screen.findByRole('link', { name: bnText('voice.newQuestion') })
    expect(fresh).toHaveAttribute('href', '/app/ask')
    await user.click(fresh)
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: bnText('voice.delete.button') })).toBeNull(),
    )
  })

  it('a verified call-centre number becomes a call button', async () => {
    voiceServer({
      script: [
        turn({
          action: 'escalate',
          question: null,
          escalation: escalation('asks_for_human', 'কৃষি কর্মকর্তার সাথে কথা বলুন।'),
        }),
      ],
    })
    server.use(
      http.get('*/api/v1/help/contacts', () =>
        HttpResponse.json({
          ...NO_HELP,
          call_centre: {
            number: '16123',
            hours_bn: 'সকাল ৯টা থেকে',
            hours_en: 'From 9 am',
            source_url: 'https://dae.gov.bd',
          },
        }),
      ),
    )
    const user = userEvent.setup()
    renderApp('/app/ask')
    await user.type(await textBox(), 'অফিসার')
    await user.click(screen.getByRole('button', { name: bnText('voice.text.send') }))
    const call = await screen.findByRole('link', { name: /কৃষি কল সেন্টার/ })
    expect(call).toHaveAttribute('href', 'tel:16123')
    expect(screen.getByText('সকাল ৯টা থেকে')).toBeInTheDocument()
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

  it('offline on the first question: queued, not a generic error (no conversation yet)', async () => {
    const api = voiceServer({ script: [] })
    let creates = 0
    server.use(
      http.post('*/api/v1/voice/conversations', () => {
        creates += 1
        return HttpResponse.error() // the network drops while opening the conversation
      }),
    )
    const user = userEvent.setup()
    renderApp('/app/ask')
    await user.type(await textBox(), 'দাগ')
    await user.click(screen.getByRole('button', { name: bnText('voice.text.send') }))
    const notes = [bnText('voice.turn.queuedOffline'), bnText('voice.turn.queueFull')]
    expect(await screen.findByText((text) => notes.includes(text))).toBeInTheDocument()
    expect(screen.queryByText(bnText('voice.error.generic'))).toBeNull()
    expect(creates).toBe(1)
    expect(api.sent).toHaveLength(0)
  })

  it('back online: a question queued before its conversation existed opens one, then is sent', async () => {
    const api = voiceServer({ script: [turn({ status: 'queued', action: null })] })
    const queued = {
      key: 'a'.repeat(32),
      conversationId: '',
      region: 'BD-C',
      text: 'পাতায় দাগ',
      createdAt: 1,
    }
    vi.spyOn(voiceOutbox, 'list').mockResolvedValue([queued])
    const add = vi.spyOn(voiceOutbox, 'add').mockResolvedValue(true)
    const remove = vi.spyOn(voiceOutbox, 'remove').mockResolvedValue()
    renderApp('/app/ask')
    await waitFor(() => expect(api.sent).toHaveLength(1))
    expect(api.sent[0]?.key).toBe(queued.key) // same Idempotency-Key: the server dedupes
    expect(add).toHaveBeenCalledWith({ ...queued, conversationId: CONV }) // a retry reuses it
    await waitFor(() => expect(remove).toHaveBeenCalledWith(queued.key))
  })

  it('voice switched off: says so and offers nothing to press', async () => {
    voiceServer({ status: { mode: 'off' } })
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
    await waitFor(() => expect(screen.getByTestId('location').textContent).toBe('/app/ask'))
    expect(deleted).toBe(true)
  })

  it.each([
    ['timeout', 'voice.error.timeout', false],
    ['llm_unavailable', 'voice.error.llm_unavailable', true],
    ['something_new', 'voice.error.failed', false],
  ])('a failed turn (%s) says so plainly', async (code, key, officer) => {
    voiceServer({
      turns: [turn({ status: 'failed', action: null, question: null, error_code: code })],
    })
    renderApp(`/app/ask/${CONV}`)
    expect(await screen.findByText(bnText(key), {}, READY)).toBeInTheDocument()
    if (officer) expect(await screen.findByText(bnText('voice.help.title'))).toBeInTheDocument()
    else expect(screen.queryByText(bnText('voice.help.title'))).toBeNull()
  })
})
