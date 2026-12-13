import { describe, expect, it } from 'vitest'
import { toConfig, toHelp, toTurn, type ApiDiagnosis, type ApiStatus, type ApiTurn } from './api'

const status = (over: Partial<ApiStatus> = {}): ApiStatus => ({
  mode: 'live',
  stt: 'sarvam',
  max_seconds: 30,
  max_audio_bytes: 1_048_576,
  audio_types: ['audio/webm'],
  consent_granted: false,
  retention_days: 30,
  ...over,
})

const raw = (over: Partial<ApiTurn> = {}): ApiTurn => ({
  id: 't1',
  conversation_id: 'c1',
  seq: 1,
  status: 'done',
  input: 'text',
  transcript: 'পাতায় দাগ',
  action: 'not_sure',
  question: null,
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
})

const photo = (over: Partial<ApiDiagnosis> = {}): ApiDiagnosis => ({
  scan_id: 's1',
  status: 'diagnosed',
  disease: 'brown_spot',
  disease_bn: 'বাদামি দাগ রোগ',
  disease_en: 'Brown spot',
  confidence_band: 'medium',
  reason: null,
  ...over,
})

describe('toConfig', () => {
  it.each([
    [status(), true, true],
    [status({ stt: 'fake' }), true, true],
    [status({ stt: 'browser' }), true, false], // the phone's own recognition sends text
    [status({ mode: 'text_only' }), true, false],
    [status({ audio_types: [] }), true, false],
    [status({ mode: 'off' }), false, false],
  ])('%o -> enabled %s, server STT %s', (s, enabled, serverStt) => {
    const c = toConfig(s)
    expect(c.enabled).toBe(enabled)
    expect(c.server_stt).toBe(serverStt)
  })
})

describe('toTurn', () => {
  it('advice after an answer names the disease and says it came from the answer', () => {
    const t = toTurn(
      raw({
        input: 'answer',
        action: 'advise',
        disease: { code: 'brown_spot', bn: 'বাদামি দাগ রোগ', en: 'Brown spot' },
      }),
    )
    expect(t.reply).toMatchObject({ action: 'advise', disease: 'brown_spot', basis: 'answer' })
    expect(t.reply?.disease_en).toBe('Brown spot')
  })

  it('advice from a diagnosed photo says "from the photo"', () => {
    const t = toTurn(raw({ action: 'advise', diagnosis: photo() }))
    expect(t.reply).toMatchObject({ disease: 'brown_spot', basis: 'photo' })
  })

  it('a healthy photo becomes the healthy card, not a disease', () => {
    const t = toTurn(
      raw({ action: 'advise', diagnosis: photo({ status: 'healthy', disease: null }) }),
    )
    expect(t.reply?.disease).toBe('healthy')
  })

  it('"not sure" keeps the photo reason, otherwise asks for more', () => {
    expect(
      toTurn(raw({ diagnosis: photo({ status: 'not_sure', reason: 'poor_image' }) })).reply?.reason,
    ).toBe('poor_image')
    expect(toTurn(raw()).reply?.reason).toBe('need_more_info')
  })

  it('a hand-over carries the server wording in both languages', () => {
    const t = toTurn(
      raw({
        action: 'escalate',
        escalation: {
          reason: 'dose_question',
          message_bn: 'মাত্রা বলি না',
          message_en: 'No doses',
        },
      }),
    )
    expect(t.reply).toMatchObject({
      reason: 'dose_question',
      message: { bn: 'মাত্রা বলি না', en: 'No doses' },
    })
  })

  it('a question keeps the bank ids and both languages', () => {
    const t = toTurn(
      raw({
        action: 'ask',
        question: {
          id: 'spot_shape',
          text_bn: 'দাগ কেমন?',
          text_en: 'Spots?',
          options: [{ id: 'spot_shape.unknown', text_bn: 'জানি না', text_en: "Don't know" }],
        },
      }),
    )
    expect(t.reply?.question?.options[0]).toEqual({
      id: 'spot_shape.unknown',
      text: { bn: 'জানি না', en: "Don't know" },
    })
  })

  it('no reply until the turn is done', () => {
    expect(toTurn(raw({ status: 'transcribed', action: null })).reply).toBeNull()
    expect(toTurn(raw({ status: 'failed', action: null, error_code: 'timeout' })).reply).toBeNull()
  })
})

describe('toHelp', () => {
  it('no verified number means no call centre', () => {
    const h = toHelp({
      region: 'BD-C',
      call_centre: null,
      office_guidance_bn: 'অফিস',
      office_guidance_en: 'Office',
    })
    expect(h).toEqual({ callCentre: null, guidance: { bn: 'অফিস', en: 'Office' } })
  })
})
