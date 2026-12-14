/**
 * Voice agent API (contract `docs/plans/phase-13-voice-api-contract.md`). The server shapes (`Api*`)
 * are turned into the screen's view model by pure functions (`toTurn`, `toConfig`, `toHelp`), so the
 * screen does not depend on the wire format.
 */
import { useEffect, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../lib/api'
import type { Advice, Citation } from '../scans/api'

type Text = { bn: string; en: string }
export type VoiceAction = 'ask' | 'advise' | 'not_sure' | 'escalate' | 'out_of_scope'
export type TurnStatus = 'queued' | 'transcribed' | 'done' | 'failed'

// ------------------------------------------------------------------------------- server shapes
export interface ApiStatus {
  mode: 'off' | 'text_only' | 'live'
  stt: 'sarvam' | 'browser' | 'fake'
  max_seconds: number
  segment_seconds?: number // absent on servers from before pieces (then 28)
  max_audio_bytes: number
  audio_types: string[]
  consent_granted: boolean
  retention_days: number
}

interface ApiOption {
  id: string
  text_bn: string
  text_en: string
}

export interface ApiDiagnosis {
  scan_id: string | null
  status: 'diagnosed' | 'not_sure' | 'healthy'
  disease: string | null
  disease_bn: string | null
  disease_en: string | null
  confidence_band: 'high' | 'medium' | null
  reason: string | null
}

export interface ApiTurn {
  id: string
  conversation_id: string
  seq: number
  status: TurnStatus
  input: 'audio' | 'text' | 'answer'
  transcript: string | null
  action: VoiceAction | null
  question: { id: string; text_bn: string; text_en: string; options: ApiOption[] } | null
  diagnosis: ApiDiagnosis | null
  disease?: { code: string; bn: string; en: string } | null
  advice: Advice | null
  advice_source: 'llm' | 'static_card' | null
  citations: Citation[]
  escalation: { reason: string; message_bn: string; message_en: string } | null
  error_code: string | null
  reviewed_by_agronomist: false
  created_at: string
  synthetic: boolean
}

export interface ApiConversation {
  id: string
  status: 'open' | 'closed' | 'escalated'
  region_code: string
  scan_id: string | null
  clarify_count: number
  created_at: string
  expires_at: string
  synthetic: boolean
  turns?: ApiTurn[]
}

export interface ApiHelp {
  region: string
  call_centre: { number: string; hours_bn: string; hours_en: string; source_url: string } | null
  office_guidance_bn: string
  office_guidance_en: string
}

interface ApiConsent {
  purpose: string
  title: Text
  body: Text
  granted: boolean
}

// ---------------------------------------------------------------------------------- view model
export interface VoiceConfig {
  mode: ApiStatus['mode']
  enabled: boolean
  /** The server transcribes uploaded audio; otherwise the phone's own speech recognition is used. */
  server_stt: boolean
  max_seconds: number
  /** Length of one recorded piece (the speech service takes at most 30 s per call). */
  segment_seconds: number
  max_audio_bytes: number
  audio_types: string[]
  retention_days: number
  consent_granted: boolean
}

export interface BankQuestion {
  id: string
  text: Text
  options: { id: string; text: Text }[]
}

export interface VoiceReply {
  action: VoiceAction
  reason: string
  question?: BankQuestion
  disease?: string
  disease_bn?: string
  disease_en?: string
  basis?: 'photo' | 'answer' | 'words'
  advice?: Advice | null
  advice_source?: 'llm' | 'static_card' | 'none'
  /** The server's own wording for a hand-over or an off-topic question. */
  message?: Text
}

export interface VoiceTurn {
  id: string
  conversation_id: string
  status: TurnStatus
  input_kind: 'audio' | 'text' | 'answer'
  transcript: string | null
  action: VoiceAction | null
  reply: VoiceReply | null
  citations: Citation[]
  error_code: string | null
  created_at: string
  reviewed_by_agronomist: false
  synthetic: boolean
}

export interface VoiceConversation extends Omit<ApiConversation, 'turns'> {
  turns: VoiceTurn[]
}

export interface HelpContacts {
  callCentre: { number: string; hours: Text } | null
  guidance: Text
}

/** What a turn carries. `key` is the Idempotency-Key: a resend with it never makes a second turn. */
export interface TurnInput {
  key: string
  conversationId: string
  /** The recorded pieces (one before pieces existed: a single Blob may still sit in the outbox). */
  audio?: Blob | Blob[]
  text?: string
  answerOptionId?: string
  image?: Blob
}

export const POLL_MS = 2_000
/** The contract's 90 s: after this the screen stops waiting (a later GET still works). */
export const MAX_POLLS = 45
const UPLOAD_TIMEOUT_MS = 60_000
const EXT = new Map([
  ['audio/webm', 'webm'],
  ['audio/ogg', 'ogg'],
  ['audio/mp4', 'm4a'],
  ['audio/wav', 'wav'],
])

export function toConfig(s: ApiStatus): VoiceConfig {
  return {
    mode: s.mode,
    enabled: s.mode !== 'off',
    server_stt: s.mode === 'live' && s.stt !== 'browser' && s.audio_types.length > 0,
    max_seconds: s.max_seconds,
    segment_seconds: s.segment_seconds ?? 28,
    max_audio_bytes: s.max_audio_bytes,
    audio_types: s.audio_types,
    retention_days: s.retention_days,
    consent_granted: s.consent_granted,
  }
}

function toReply(raw: ApiTurn): VoiceReply | null {
  if (!raw.action) return null
  const dx = raw.diagnosis
  const reply: VoiceReply = { action: raw.action, reason: raw.escalation?.reason ?? '' }
  if (raw.escalation)
    reply.message = { bn: raw.escalation.message_bn, en: raw.escalation.message_en }
  if (raw.action === 'ask' && raw.question) {
    reply.question = {
      id: raw.question.id,
      text: { bn: raw.question.text_bn, en: raw.question.text_en },
      options: raw.question.options.map((o) => ({
        id: o.id,
        text: { bn: o.text_bn, en: o.text_en },
      })),
    }
  }
  if (raw.action === 'advise') {
    const fromPhoto = dx?.status === 'diagnosed' && !!dx.disease
    reply.disease =
      raw.disease?.code ??
      (fromPhoto ? (dx?.disease ?? undefined) : undefined) ??
      (dx?.status === 'healthy' ? 'healthy' : undefined)
    reply.disease_bn = raw.disease?.bn ?? dx?.disease_bn ?? undefined
    reply.disease_en = raw.disease?.en ?? dx?.disease_en ?? undefined
    reply.basis =
      raw.input === 'answer'
        ? 'answer'
        : fromPhoto && dx?.disease === reply.disease
          ? 'photo'
          : 'words'
    reply.advice = raw.advice
    reply.advice_source = raw.advice_source ?? 'none'
  }
  if (raw.action === 'not_sure') {
    reply.reason = dx?.status === 'not_sure' && dx.reason ? dx.reason : 'need_more_info'
  }
  return reply
}

export function toTurn(raw: ApiTurn): VoiceTurn {
  return {
    id: raw.id,
    conversation_id: raw.conversation_id,
    status: raw.status,
    input_kind: raw.input,
    transcript: raw.transcript,
    action: raw.action,
    reply: raw.status === 'done' ? toReply(raw) : null,
    citations: raw.citations ?? [],
    error_code: raw.error_code,
    created_at: raw.created_at,
    reviewed_by_agronomist: false,
    synthetic: raw.synthetic,
  }
}

export function toConversation(raw: ApiConversation): VoiceConversation {
  return { ...raw, turns: (raw.turns ?? []).map(toTurn) }
}

export function toHelp(raw: ApiHelp): HelpContacts {
  return {
    callCentre: raw.call_centre
      ? {
          number: raw.call_centre.number,
          hours: { bn: raw.call_centre.hours_bn, en: raw.call_centre.hours_en },
        }
      : null,
    guidance: { bn: raw.office_guidance_bn, en: raw.office_guidance_en },
  }
}

export const voiceKeys = {
  config: ['voice', 'config'] as const,
  conversation: (id: string) => ['voice', 'conversation', id] as const,
  turn: (id: string) => ['voice', 'turn', id] as const,
  help: (region: string) => ['help', region] as const,
}

export const voiceApi = {
  config: async () => toConfig(await api.get<ApiStatus>('/api/v1/voice/status')),
  /** The voice consent wording (bn + en) from the app's consent list. */
  async consent(): Promise<{ title: Text; body: Text; granted: boolean }> {
    const { consents } = await api.get<{ consents: ApiConsent[] }>('/api/v1/me/consents')
    const voice = consents.find((c) => c.purpose === 'voice_processing')
    if (!voice) throw new Error('voice consent text missing')
    return voice
  },
  setConsent: (granted: boolean) =>
    api.put<{ consents: ApiConsent[] }>('/api/v1/me/consents', {
      purpose: 'voice_processing',
      granted,
    }),
  createConversation: async (regionCode: string, scanId?: string) =>
    toConversation(
      await api.post<ApiConversation>('/api/v1/voice/conversations', {
        region_code: regionCode,
        ...(scanId ? { scan_id: scanId } : {}),
      }),
    ),
  conversation: async (id: string) =>
    toConversation(await api.get<ApiConversation>(`/api/v1/voice/conversations/${id}`)),
  deleteConversation: (id: string) => api.delete<void>(`/api/v1/voice/conversations/${id}`),
  turn: async (id: string) => toTurn(await api.get<ApiTurn>(`/api/v1/voice/turns/${id}`)),
  help: async (region: string) =>
    toHelp(await api.get<ApiHelp>(`/api/v1/help/contacts?region=${encodeURIComponent(region)}`)),
  sendTurn(input: TurnInput): Promise<{ turn_id: string; status: TurnStatus }> {
    const form = new FormData()
    const pieces = input.audio ? (Array.isArray(input.audio) ? input.audio : [input.audio]) : []
    pieces.forEach((piece, i) => {
      const type = piece.type.split(';')[0] ?? ''
      form.append('audio', piece, `question-${i + 1}.${EXT.get(type) ?? 'webm'}`)
    })
    if (input.text !== undefined) form.append('text', input.text)
    if (input.answerOptionId) form.append('answer_option_id', input.answerOptionId)
    if (input.image) form.append('image', input.image, 'photo.jpg')
    return api.post(`/api/v1/voice/conversations/${input.conversationId}/turns`, form, {
      headers: { 'Idempotency-Key': input.key },
      timeoutMs: UPLOAD_TIMEOUT_MS,
    })
  },
}

export function isFinished(turn: VoiceTurn | undefined): boolean {
  return turn?.status === 'done' || turn?.status === 'failed'
}

export function useVoiceConfig() {
  return useQuery({ queryKey: voiceKeys.config, queryFn: voiceApi.config, staleTime: 60_000 })
}

export function useConversation(id: string | undefined) {
  return useQuery({
    queryKey: voiceKeys.conversation(id ?? ''),
    queryFn: () => voiceApi.conversation(id ?? ''),
    enabled: !!id,
  })
}

/**
 * Live turn updates over Server-Sent Events (D-054). Each `status` event carries the same JSON as
 * GET /voice/turns/{id}; it goes straight into the query cache. Returns whether the stream is
 * healthy, so polling can slow down; any error, `timeout` or a browser without EventSource means
 * plain polling, exactly as before.
 */
export function useTurnEvents(id: string | undefined): boolean {
  const client = useQueryClient()
  const [live, setLive] = useState(false)
  useEffect(() => {
    if (!id || typeof EventSource === 'undefined') return
    const source = new EventSource(`/api/v1/voice/turns/${encodeURIComponent(id)}/events`)
    const stop = () => {
      source.close()
      setLive(false)
    }
    source.addEventListener('open', () => setLive(true))
    source.addEventListener('status', (event) => {
      try {
        const turn = toTurn(JSON.parse((event as MessageEvent<string>).data) as ApiTurn)
        client.setQueryData(voiceKeys.turn(id), turn)
        if (isFinished(turn)) stop()
      } catch {
        stop() // a malformed frame: fall back to polling
      }
    })
    source.addEventListener('timeout', stop)
    source.addEventListener('error', stop) // also stops EventSource's own reconnect loop
    return stop
  }, [id, client])
  return live
}

/** While a stream is healthy, polling is only a slow safety net. */
export const STREAM_POLL_MS = 8_000

/** Poll a turn every 2 s until it is done or failed, for at most 90 s (`gaveUp` after that). */
export function useTurnPoll(id: string | undefined) {
  const live = useTurnEvents(id)
  const query = useQuery({
    queryKey: voiceKeys.turn(id ?? ''),
    queryFn: () => voiceApi.turn(id ?? ''),
    enabled: !!id,
    refetchInterval: (q) =>
      isFinished(q.state.data) || q.state.dataUpdateCount >= MAX_POLLS
        ? false
        : live
          ? STREAM_POLL_MS
          : POLL_MS,
  })
  const polls = useQueryClient().getQueryState(voiceKeys.turn(id ?? ''))?.dataUpdateCount ?? 0
  const gaveUp = !!id && !isFinished(query.data) && polls >= MAX_POLLS
  return { ...query, gaveUp, live }
}

export function useHelpContacts(region: string, enabled = true) {
  return useQuery({
    queryKey: voiceKeys.help(region),
    queryFn: () => voiceApi.help(region),
    enabled,
    staleTime: 10 * 60_000,
  })
}
