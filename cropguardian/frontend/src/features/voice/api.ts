import { useQuery } from '@tanstack/react-query'
import { api } from '../../lib/api'
import type { Advice, Citation, OutbreakAlert } from '../scans/api'

export type VoiceAction =
  'ask' | 'advise' | 'not_sure' | 'escalate' | 'out_of_scope' | 'area_alerts'

export interface VoiceConfig {
  mode: 'off' | 'text_only' | 'live'
  enabled: boolean
  server_stt: boolean
  max_seconds: number
  max_audio_kb: number
  retention_days: number
  consent_granted: boolean
}

export interface VoiceConsent {
  purpose: 'voice_processing'
  version: string
  title: { bn: string; en: string }
  body: { bn: string; en: string }
  granted: boolean
}

export interface BankQuestion {
  id: string
  text: { bn: string; en: string }
  options: { id: string; text: { bn: string; en: string } }[]
}

export interface VoiceReply {
  action: VoiceAction
  reason: string
  question?: BankQuestion
  disease?: string
  disease_bn?: string
  disease_en?: string
  basis?: 'photo' | 'answer' | 'words'
  band?: 'high' | 'medium' | null
  advice?: Advice | null
  advice_source?: 'llm' | 'static_card' | 'none'
  alerts?: OutbreakAlert[]
}

export interface VoiceTurn {
  id: string
  conversation_id: string
  status: 'queued' | 'processing' | 'done' | 'failed'
  input_kind: 'audio' | 'text' | 'answer'
  answer_option_id: string | null
  transcript: string | null
  action: VoiceAction | null
  reply: VoiceReply | null
  citations: Citation[]
  error_code: string | null
  created_at: string
  reviewed_by_agronomist: false
  synthetic: boolean
}

export interface VoiceConversation {
  id: string
  status: 'open' | 'closed' | 'escalated'
  region_code: string
  scan_id: string | null
  clarify_count: number
  created_at: string
  expires_at: string
  synthetic: boolean
  turns: VoiceTurn[]
}

export interface HelpContacts {
  region_code: string
  contacts: {
    id: string
    kind: string
    phone: string
    name: { bn: string; en: string }
    hours: { bn: string; en: string }
  }[]
  guidance: { bn: string; en: string }
}

/** What a turn carries. `key` is the Idempotency-Key: a resend with it never makes a second turn. */
export interface TurnInput {
  key: string
  conversationId: string
  audio?: Blob
  text?: string
  sttSource?: 'browser'
  answerOptionId?: string
  scanId?: string
}

export const POLL_MS = 2_000
const UPLOAD_TIMEOUT_MS = 60_000

export const voiceKeys = {
  config: ['voice', 'config'] as const,
  consent: ['voice', 'consent'] as const,
  conversation: (id: string) => ['voice', 'conversation', id] as const,
  turn: (id: string) => ['voice', 'turn', id] as const,
  help: (region: string) => ['help', region] as const,
}

export const voiceApi = {
  config: () => api.get<VoiceConfig>('/api/v1/voice/config'),
  consent: () => api.get<VoiceConsent>('/api/v1/voice/consent'),
  setConsent: (granted: boolean) => api.put<VoiceConsent>('/api/v1/voice/consent', { granted }),
  createConversation: (regionCode: string, scanId?: string) =>
    api.post<VoiceConversation>('/api/v1/voice/conversations', {
      region_code: regionCode,
      ...(scanId ? { scan_id: scanId } : {}),
    }),
  conversation: (id: string) => api.get<VoiceConversation>(`/api/v1/voice/conversations/${id}`),
  deleteConversation: (id: string) => api.delete<void>(`/api/v1/voice/conversations/${id}`),
  turn: (id: string) => api.get<VoiceTurn>(`/api/v1/voice/turns/${id}`),
  help: (region: string) =>
    api.get<HelpContacts>(`/api/v1/help/contacts?region=${encodeURIComponent(region)}`),
  sendTurn(input: TurnInput): Promise<VoiceTurn> {
    const form = new FormData()
    form.append('conversation_id', input.conversationId)
    if (input.audio) form.append('audio', input.audio, 'question.wav')
    if (input.text !== undefined) form.append('text', input.text)
    if (input.sttSource) form.append('stt_source', input.sttSource)
    if (input.answerOptionId) form.append('answer_option_id', input.answerOptionId)
    if (input.scanId) form.append('scan_id', input.scanId)
    return api.post<VoiceTurn>('/api/v1/voice/turns', form, {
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

/** Poll a queued turn every 2 s; stops by itself once the turn is done or failed. */
export function useTurnPoll(id: string | undefined) {
  return useQuery({
    queryKey: voiceKeys.turn(id ?? ''),
    queryFn: () => voiceApi.turn(id ?? ''),
    enabled: !!id,
    refetchInterval: (query) => (isFinished(query.state.data) ? false : POLL_MS),
  })
}

export function useHelpContacts(region: string, enabled = true) {
  return useQuery({
    queryKey: voiceKeys.help(region),
    queryFn: () => voiceApi.help(region),
    enabled,
    staleTime: 10 * 60_000,
  })
}
