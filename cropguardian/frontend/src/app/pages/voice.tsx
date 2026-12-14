/**
 * Voice agent (plan.md P7): ask about a rice problem by voice or text, answer follow-up questions
 * with buttons, get KB-cited advice read aloud, or be sent to a person. A separate route chunk.
 *
 * Flow per turn: (consent) -> record in the phone's own format (+ optional leaf photo) -> POST
 * /voice/conversations/{id}/turns -> poll every 2 s (90 s cap) -> show "you said" + the agent's reply. Offline turns wait in the voice outbox and are resent with
 * the same Idempotency-Key. Model and KB text is rendered as plain text only.
 */
import { useQueryClient } from '@tanstack/react-query'
import {
  ChevronRight,
  CircleAlert,
  CircleHelp,
  ImageIcon,
  ImagePlus,
  Leaf,
  MessageCircle,
  Mic,
  Phone,
  Send,
  Share2,
  ShieldAlert,
  Square,
  Trash2,
  UserRound,
  Volume2,
  VolumeX,
  X,
  type LucideIcon,
} from 'lucide-react'
import { useCallback, useEffect, useId, useMemo, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { useMotionPolicy } from '../../design/useMotion'
import { Button } from '../../components/ui/button'
import { Textarea } from '../../components/ui/input'
import { ConfirmDialog, Sheet } from '../../components/ui/modal'
import { EmptyState, ErrorState, SkeletonCard } from '../../components/ui/states'
import {
  AdviceCard,
  CitationsCard,
  ListenButton,
  useSpeech,
} from '../../features/scans/AdviceViews'
import { compressPhoto, newIdempotencyKey } from '../../features/scans/api'
import { savedRegion } from '../../features/scans/region'
import {
  isFinished,
  useConversation,
  useHelpContacts,
  useTurnPoll,
  useVoiceConfig,
  voiceApi,
  voiceKeys,
  type TurnInput,
  type VoiceConfig,
  type VoiceConversation,
  type VoiceReply,
  type VoiceTurn,
} from '../../features/voice/api'
import { browserSttSupported, listenOnce } from '../../features/voice/browserStt'
import { chime, primeChime } from '../../features/voice/chime'
import {
  RecorderError,
  micSupported,
  startRecording,
  type Recording,
} from '../../features/voice/recorder'
import { isLocale } from '../../i18n'
import { ApiError } from '../../lib/api'
import { cn } from '../../lib/cn'
import { formatNumber } from '../../lib/format'
import { flushOutbox, voiceOutbox, type VoiceOutboxItem } from '../../lib/outbox'
import { useOnline } from '../../lib/useOnline'
import { useUiPrefs } from '../../lib/uiPrefs'

type MicState = 'idle' | 'recording' | 'sending'
type Notice =
  | { kind: 'error'; code: string; requestId?: string }
  | { kind: 'mic'; code: 'denied' | 'unsupported' | 'tooShort' }
  | { kind: 'queued' }
  | { kind: 'queueFull' }

function useLocale(): 'bn' | 'en' {
  const { i18n } = useTranslation()
  return isLocale(i18n.language) ? i18n.language : 'bn'
}

/** Bangla or English text from a {bn, en} pair (no dynamic property access). */
function pick(text: { bn: string; en: string }, locale: 'bn' | 'en'): string {
  return locale === 'bn' ? text.bn : text.en
}

/** What is read aloud when a reply arrives: always the Bangla wording, the farmer's language,
 * so people who cannot read well hear the whole answer, including a question's options. */
export function spokenReply(turn: VoiceTurn, t: TFunction): string {
  if (turn.status === 'failed') {
    return t(`voice.error.${turn.error_code ?? 'failed'}`, {
      defaultValue: t('voice.error.failed'),
    })
  }
  const reply = turn.reply
  if (turn.status !== 'done' || !reply) return ''
  const parts: string[] = []
  switch (reply.action) {
    case 'ask':
      if (reply.question) {
        parts.push(t('voice.question.title'), reply.question.text.bn)
        reply.question.options.forEach((o, i) =>
          parts.push(`${formatNumber(i + 1, 'bn')}. ${o.text.bn}`),
        )
        parts.push(t('voice.question.orSpeak'))
      }
      break
    case 'advise':
      if (reply.disease === 'healthy') parts.push(t('voice.advice.healthy'))
      else {
        const name = reply.disease_bn ?? ''
        parts.push(t(`voice.advice.${reply.basis ?? 'words'}`, { name }))
        if (reply.advice) {
          parts.push(reply.advice.summary_bn, ...reply.advice.steps_bn, reply.advice.safety_bn)
        }
      }
      break
    case 'not_sure':
      parts.push(
        t(`voice.notSure.${reply.reason}`, { defaultValue: t('voice.notSure.need_more_info') }),
      )
      break
    case 'escalate':
      parts.push(reply.message?.bn ?? t('voice.escalate.human_requested'))
      break
    case 'out_of_scope':
      parts.push(reply.message?.bn ?? t('voice.outOfScope.not_rice'))
      break
  }
  return parts.filter(Boolean).join(' ')
}

/** Whether this phone has a Bangla text-to-speech voice: undefined while the list loads. */
function useBanglaVoice(): boolean | undefined {
  const [has, setHas] = useState<boolean>()
  useEffect(() => {
    const synth = typeof window !== 'undefined' ? window.speechSynthesis : undefined
    if (!synth?.getVoices) return
    const check = () => {
      const voices = synth.getVoices()
      if (voices.length > 0) setHas(voices.some((v) => v.lang.toLowerCase().startsWith('bn')))
    }
    check()
    synth.addEventListener?.('voiceschanged', check)
    return () => synth.removeEventListener?.('voiceschanged', check)
  }, [])
  return has
}

function isNetworkError(err: unknown): boolean {
  return err instanceof ApiError && err.status === 0
}

const toInput = (item: VoiceOutboxItem): TurnInput => ({
  key: item.key,
  conversationId: item.conversationId,
  audio: item.audio,
  text: item.text,
  answerOptionId: item.answerOptionId,
  image: item.image,
})

// ------------------------------------------------------------------------------------- page
export function VoicePage() {
  const { t, i18n } = useTranslation()
  const { id } = useParams()
  const [search] = useSearchParams()
  const scanId = search.get('scan') ?? undefined
  const navigate = useNavigate()
  const client = useQueryClient()
  const online = useOnline()
  const config = useVoiceConfig()
  const conversation = useConversation(id)
  const [pendingId, setPendingId] = useState<string>()
  const poll = useTurnPoll(pendingId)
  const [mic, setMic] = useState<MicState>('idle')
  const [notice, setNotice] = useState<Notice>()
  const [consentOpen, setConsentOpen] = useState(false)
  const [deleteOpen, setDeleteOpen] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [photo, setPhoto] = useState<Blob>()
  const textRef = useRef<HTMLTextAreaElement>(null)
  const typeInstead = useRef(false)
  // runs after the sheet's own effect has closed the native <dialog>, which hands focus back to
  // the mic button; "not now" means typing, so the text box gets it instead
  useEffect(() => {
    if (consentOpen || !typeInstead.current) return
    typeInstead.current = false
    textRef.current?.focus()
  }, [consentOpen])
  const locale = useLocale()

  const refresh = useCallback(
    (conversationId: string) =>
      client.invalidateQueries({ queryKey: voiceKeys.conversation(conversationId) }),
    [client],
  )

  // a polled turn finished: show it in the thread
  const speech = useSpeech()
  const bangla = useBanglaVoice()
  const canRead = speech.supported && bangla !== false
  // stored with the other per-device UI preferences (the one module allowed web storage)
  const [{ voiceAutoRead: autoRead }, setPrefs] = useUiPrefs()
  const toggleAutoRead = () => {
    const next = !autoRead
    setPrefs({ voiceAutoRead: next })
    if (!next) speech.stop()
  }
  const announced = useRef<string>()
  const { speak } = speech
  useEffect(() => {
    if (!(pendingId && poll.data && isFinished(poll.data))) return
    void refresh(poll.data.conversation_id)
    if (announced.current === poll.data.id) return
    announced.current = poll.data.id // only a reply that just arrived, never old turns on reload
    if (poll.data.input_kind === 'audio') chime('done')
    const words = autoRead && canRead ? spokenReply(poll.data, i18n.getFixedT('bn')) : ''
    if (words) speak(words, 'bn-BD')
  }, [pendingId, poll.data, refresh, autoRead, canRead, speak, i18n])
  const waiting = !!pendingId && !isFinished(poll.data) && !poll.gaveUp

  // back online: send what waited, with the same keys (the server dedupes)
  useEffect(() => {
    if (!online) return
    let opened: string | undefined
    const sendQueued = async (item: VoiceOutboxItem) => {
      let conversationId = item.conversationId
      if (!conversationId) {
        conversationId = (
          await voiceApi.createConversation(item.region ?? savedRegion(), item.scanId)
        ).id
        // a retry after a lost connection reuses this conversation instead of opening another
        await voiceOutbox.add({ ...item, conversationId })
        opened = conversationId
      }
      return voiceApi.sendTurn(toInput({ ...item, conversationId }))
    }
    void flushOutbox(sendQueued, isNetworkError, voiceOutbox).then((sent) => {
      if (sent > 0 && id) void refresh(id)
      else if (sent > 0 && opened) navigate(`/app/ask/${opened}`, { replace: true })
    })
  }, [online, id, refresh, navigate])

  const ensureConversation = async (): Promise<string> => {
    if (id) return id
    const created = await voiceApi.createConversation(savedRegion(), scanId)
    client.setQueryData(voiceKeys.conversation(created.id), { ...created, turns: [] })
    navigate(`/app/ask/${created.id}`, { replace: true })
    return created.id
  }

  const send = async (input: Omit<TurnInput, 'key' | 'conversationId' | 'image'>) => {
    speech.stop()
    setNotice(undefined)
    setMic('sending')
    try {
      let conversationId = id ?? ''
      if (online) {
        try {
          conversationId = await ensureConversation()
        } catch (err) {
          if (!isNetworkError(err)) throw err // offline after all: queue, create it later
        }
      }
      const full: TurnInput = { ...input, image: photo, key: newIdempotencyKey(), conversationId }
      setPhoto(undefined)
      if (!conversationId || !online) {
        const queued = { ...full, region: savedRegion(), scanId, createdAt: Date.now() }
        const ok = await voiceOutbox.add(queued)
        setNotice({ kind: ok ? 'queued' : 'queueFull' })
        return
      }
      try {
        const sent = await voiceApi.sendTurn(full)
        setPendingId(sent.turn_id)
        void refresh(conversationId)
      } catch (err) {
        if (!isNetworkError(err)) throw err
        const ok = await voiceOutbox.add({ ...full, createdAt: Date.now() })
        setNotice({ kind: ok ? 'queued' : 'queueFull' })
      }
    } catch (err) {
      const code = err instanceof ApiError ? err.code : 'generic'
      if (code === 'consent_required') setConsentOpen(true)
      setNotice({
        kind: 'error',
        code,
        requestId: err instanceof ApiError ? err.requestId : undefined,
      })
    } finally {
      setMic('idle')
    }
  }

  const recording = useRef<Recording>()
  const stopListening = useRef<() => void>()
  const cancelled = useRef(false)
  const [seconds, setSeconds] = useState(0)
  useEffect(() => {
    if (mic !== 'recording') return
    const timer = setInterval(() => setSeconds((s) => s + 1), 1000)
    return () => clearInterval(timer)
  }, [mic])
  useEffect(() => () => recording.current?.cancel(), [])

  const micFailed = (err: unknown) => {
    const reason = err instanceof RecorderError ? err.reason : 'unsupported'
    const code =
      reason === 'denied' ? 'denied' : reason === 'too_short' ? 'tooShort' : 'unsupported'
    setNotice({ kind: 'mic', code })
    setMic('idle')
    if (code !== 'tooShort') textRef.current?.focus()
  }

  const startMic = async (consentJustGiven = false) => {
    const cfg = config.data
    if (!cfg) return
    if (!cfg.consent_granted && !consentJustGiven) {
      setConsentOpen(true)
      return
    }
    setNotice(undefined)
    setSeconds(0)
    cancelled.current = false
    speech.stop() // never record our own read-aloud voice
    primeChime() // inside the tap, so the browser lets the chime play
    if (cfg.server_stt && micSupported()) {
      try {
        recording.current = await startRecording(
          cfg.max_seconds,
          cfg.audio_types,
          cfg.segment_seconds,
        )
        setMic('recording')
        chime('ready') // the microphone is open and recording
        const audio = await recording.current.done
        recording.current = undefined
        await send({ audio })
      } catch (err) {
        recording.current = undefined
        if (!cancelled.current) micFailed(err)
      }
      return
    }
    if (browserSttSupported()) {
      try {
        setMic('recording')
        chime('ready')
        const listening = listenOnce('bn-BD')
        stopListening.current = listening.stop
        const heard = await listening.done
        stopListening.current = undefined
        if (cancelled.current) return
        if (!heard) throw new RecorderError('too_short')
        await send({ text: heard })
      } catch (err) {
        micFailed(
          err instanceof Error && err.message === 'denied' ? new RecorderError('denied') : err,
        )
      }
      return
    }
    micFailed(new RecorderError('unsupported'))
  }

  const micLevel = useCallback(() => recording.current?.level?.() ?? 0, [])
  const stopMic = () => (recording.current ? recording.current.stop() : stopListening.current?.())
  const cancelMic = () => {
    cancelled.current = true
    recording.current?.cancel()
    recording.current = undefined
    stopListening.current?.()
    stopListening.current = undefined
    setMic('idle')
  }

  const grantConsent = async () => {
    await voiceApi.setConsent(true)
    // mark it at once (no refetch race), then do what the farmer asked for: start listening
    client.setQueryData<VoiceConfig>(voiceKeys.config, (c) => c && { ...c, consent_granted: true })
    setConsentOpen(false)
    void startMic(true)
  }

  const withdrawConsent = async () => {
    // the consent text promises withdrawal at any time: audio stops at once, typing keeps working
    await voiceApi.setConsent(false)
    client.setQueryData<VoiceConfig>(voiceKeys.config, (c) => c && { ...c, consent_granted: false })
  }

  const deleteConversation = async () => {
    if (!id) return
    setDeleting(true)
    try {
      await voiceApi.deleteConversation(id)
      for (const item of await voiceOutbox.list()) {
        if (item.conversationId === id) await voiceOutbox.remove(item.key)
      }
      client.removeQueries({ queryKey: voiceKeys.conversation(id) })
      navigate('/app/ask', { replace: true })
    } catch (err) {
      setNotice({ kind: 'error', code: err instanceof ApiError ? err.code : 'generic' })
    } finally {
      setDeleting(false)
      setDeleteOpen(false)
    }
  }

  if (config.isPending) return <SkeletonCard />
  if (config.isError) {
    const err = config.error
    return (
      <ErrorState
        title={t('voice.error.generic')}
        requestId={err instanceof ApiError ? err.requestId : undefined}
        onRetry={() => void config.refetch()}
      />
    )
  }
  if (!config.data.enabled) {
    return <EmptyState icon={Mic} title={t('voice.off')} description={t('voice.text.label')} />
  }
  if (id && conversation.isError) {
    return (
      <ErrorState title={t('voice.error.generic')} onRetry={() => void conversation.refetch()} />
    )
  }

  const conv = conversation.data
  const turns = conv?.turns ?? []
  const last = turns.at(-1)
  const busy = mic !== 'idle' || waiting
  const closed = conv ? conv.status !== 'open' : false
  const openQuestion =
    !busy && !closed && last?.status === 'done' && last.reply?.action === 'ask'
      ? last.reply.question
      : undefined

  return (
    <section className="relative isolate">
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-x-0 -top-10 -z-10 xl:-inset-x-6 h-[36rem] [mask-image:radial-gradient(ellipse_at_center,black_45%,transparent_78%)] bg-[radial-gradient(ellipse_at_18%_28%,color-mix(in_srgb,var(--primary)_14%,transparent),transparent_62%),radial-gradient(ellipse_at_86%_18%,color-mix(in_srgb,var(--accent)_9%,transparent),transparent_58%)]"
      />

      <div className="grid gap-6 xl:grid-cols-[minmax(0,12fr)_minmax(0,13fr)] xl:gap-8">
        <div className={cn(GLASS, 'flex flex-col p-4 sm:p-8')}>
          <Sheen />
          <header className="relative space-y-2">
            <h1>{t('voice.title')}</h1>
            <p className="text-muted">{t('voice.intro')}</p>
            {scanId || conv?.scan_id ? (
              <p className="flex items-center gap-2 text-sm text-muted">
                <ImageIcon className="h-4 w-4 shrink-0" strokeWidth={1.75} aria-hidden="true" />
                {t('voice.withPhoto')}
              </p>
            ) : null}
          </header>

          {!id && turns.length === 0 ? (
            <div className="relative mt-6">
              <StartPrompts busy={busy} onPick={(text) => void send({ text })} />
            </div>
          ) : null}

          <footer className="relative mt-auto space-y-2 pt-6 text-sm text-muted">
            <p>
              {t('voice.retention', { days: formatNumber(config.data.retention_days, locale) })}
            </p>
            {config.data.consent_granted ? (
              <p className="flex flex-wrap items-center gap-x-2">
                <span>{t('voice.consent.granted')}</span>
                <Button variant="link" size="sm" onClick={() => void withdrawConsent()}>
                  {t('voice.consent.withdraw')}
                </Button>
              </p>
            ) : null}
            {id ? (
              <div className="flex flex-wrap gap-2 pt-2">
                {closed ? null : (
                  <Button asChild variant="outline" size="sm" className={GLASS_CONTROL}>
                    <Link to="/app/ask">{t('voice.newQuestion')}</Link>
                  </Button>
                )}
                <Button
                  variant="ghost"
                  size="sm"
                  className="text-danger"
                  onClick={() => setDeleteOpen(true)}
                >
                  <Trash2 className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
                  {t('voice.delete.button')}
                </Button>
              </div>
            ) : null}
          </footer>
        </div>

        {closed ? (
          <div className={cn(GLASS, 'flex flex-col justify-center gap-4 p-6 sm:p-8')}>
            <Sheen />
            <Button asChild size="xl-farmer" className="relative">
              <Link to="/app/ask">{t('voice.newQuestion')}</Link>
            </Button>
          </div>
        ) : (
          <Composer
            mic={mic}
            processing={mic === 'sending' || waiting}
            seconds={seconds}
            maxSeconds={config.data.max_seconds}
            busy={busy}
            textRef={textRef}
            photo={photo}
            onPhoto={setPhoto}
            onMic={() => void startMic()}
            onStop={stopMic}
            onCancel={cancelMic}
            onText={(text) => void send({ text })}
            getLevel={micLevel}
            autoRead={canRead ? autoRead : undefined}
            noVoice={speech.supported && bangla === false}
            onAutoRead={toggleAutoRead}
          />
        )}
      </div>

      <div className="mx-auto mt-10 max-w-4xl space-y-8">
        {id && conversation.isPending ? <SkeletonCard /> : null}
        <h2 className="sr-only">{t('voice.thread')}</h2>
        {turns.length > 0 ? (
          <ol className="space-y-8" aria-label={t('voice.thread')}>
            {turns.map((turn, i) => (
              <li key={turn.id}>
                <TurnView
                  turn={turn.id === pendingId && poll.data ? poll.data : turn}
                  previous={turns.slice(0, i)}
                  conversation={conv}
                />
              </li>
            ))}
          </ol>
        ) : null}

        <div aria-live="polite" role="status" className="space-y-3 empty:hidden">
          {waiting || poll.gaveUp ? (
            <AgentBlock>
              <p className="text-muted">
                {poll.gaveUp ? t('voice.turn.slow') : t('voice.turn.thinking')}
              </p>
            </AgentBlock>
          ) : null}
          {speech.speaking ? (
            <AgentBlock>
              <p className="flex flex-wrap items-center gap-x-3 text-muted">
                <Volume2 className="h-4 w-4 shrink-0" strokeWidth={1.75} aria-hidden="true" />
                <span>{t('voice.read.speaking')}</span>
                <Button variant="link" size="sm" onClick={speech.stop}>
                  {t('voice.read.stop')}
                </Button>
              </p>
            </AgentBlock>
          ) : null}
          {notice ? <NoticeView notice={notice} /> : null}
        </div>

        {openQuestion ? (
          <QuestionBlock
            question={openQuestion}
            busy={busy}
            onAnswer={(option) => void send({ answerOptionId: option })}
          />
        ) : null}
      </div>

      <ConsentSheet
        open={consentOpen}
        onOpenChange={setConsentOpen}
        onAgree={grantConsent}
        onLater={() => {
          typeInstead.current = true
          setConsentOpen(false)
        }}
      />
      <ConfirmDialog
        open={deleteOpen}
        onOpenChange={setDeleteOpen}
        title={t('voice.delete.title')}
        description={t('voice.delete.body')}
        confirmLabel={t('voice.delete.confirm')}
        onConfirm={() => void deleteConversation()}
        loading={deleting}
      />
    </section>
  )
}

// ------------------------------------------------------------------------------------- surfaces
// Frosted glass built only from the theme's own tokens (no new colours): a translucent surface,
// a hairline of the text colour, an inner top highlight and a soft ambient shadow.
const GLASS =
  'relative overflow-hidden rounded-xl border border-[color-mix(in_srgb,var(--text)_12%,transparent)] bg-[color-mix(in_srgb,var(--surface)_60%,transparent)] shadow-[inset_0_1px_0_color-mix(in_srgb,var(--text)_10%,transparent),0_28px_56px_-32px_color-mix(in_srgb,var(--bg)_55%,black)] backdrop-blur-xl'
const GLASS_CONTROL =
  'border-[color-mix(in_srgb,var(--text)_14%,transparent)] bg-[color-mix(in_srgb,var(--bg)_40%,transparent)] hover:bg-[color-mix(in_srgb,var(--primary)_12%,transparent)]'
const STRAW = 'bg-accent-bg text-accent hover:bg-accent-bg hover:text-text'
const GOLD =
  'bg-[color-mix(in_srgb,var(--accent)_88%,var(--surface))] text-surface hover:bg-accent motion-ok:hover:-translate-y-px hover:shadow-md'

/** A faint reflection across the top of a glass card. */
function Sheen() {
  return (
    <span
      aria-hidden="true"
      className="pointer-events-none absolute inset-0 bg-[linear-gradient(155deg,color-mix(in_srgb,var(--primary)_10%,transparent),transparent_48%)]"
    />
  )
}

// ------------------------------------------------------------------------------------- layout
/** The agent's side of the talk hangs off one muted-gold margin rule, like a khata's margin. */
function AgentBlock({ children, urgent = false }: { children: ReactNode; urgent?: boolean }) {
  return (
    <div
      className={cn(
        'border-s-2 ps-5',
        urgent ? 'border-danger' : 'border-[color-mix(in_srgb,var(--accent)_70%,transparent)]',
      )}
    >
      {children}
    </div>
  )
}

function AgentLabel({
  icon: Icon,
  children,
  className,
}: {
  icon: LucideIcon
  children: ReactNode
  className?: string
}) {
  return (
    <p className={cn('flex items-center gap-2 text-sm font-medium text-muted', className)}>
      <Icon className="h-4 w-4 shrink-0" strokeWidth={1.75} aria-hidden="true" />
      {children}
    </p>
  )
}

/** One list of tappable rows: the agent's answer options and the example questions. */
function ChoiceList({
  items,
  busy,
  onPick,
  lang,
}: {
  items: { id: string; label: string }[]
  busy: boolean
  onPick: (id: string) => void
  lang: string
}) {
  return (
    <ul className="divide-y divide-[color-mix(in_srgb,var(--text)_9%,transparent)] overflow-hidden rounded-lg border border-[color-mix(in_srgb,var(--text)_12%,transparent)] bg-[color-mix(in_srgb,var(--bg)_35%,transparent)]">
      {items.map((item) => (
        <li key={item.id}>
          <button
            type="button"
            disabled={busy}
            onClick={() => onPick(item.id)}
            lang={lang}
            className="group flex min-h-14 w-full items-center justify-between gap-3 px-4 py-3 text-start text-base sm:px-5 sm:text-lg transition-[background-color,box-shadow] duration-base ease-standard hover:bg-[color-mix(in_srgb,var(--primary)_10%,transparent)] hover:shadow-[inset_0_0_0_1px_color-mix(in_srgb,var(--primary)_28%,transparent)] active:bg-[color-mix(in_srgb,var(--primary)_16%,transparent)] disabled:cursor-not-allowed disabled:opacity-50"
          >
            {item.label}
            <ChevronRight
              className="h-5 w-5 shrink-0 text-muted transition-[transform,color] duration-base ease-standard group-hover:text-text motion-ok:group-hover:translate-x-1 rtl:rotate-180"
              strokeWidth={1.75}
              aria-hidden="true"
            />
          </button>
        </li>
      ))}
    </ul>
  )
}

/** One example per BRRI disease; a different three each visit so the page does not feel canned. */
const EXAMPLE_KEYS = ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i'] as const

function pickExamples<T>(pool: readonly T[], n: number): T[] {
  return pool
    .map((item) => ({ item, key: Math.random() }))
    .sort((a, b) => a.key - b.key)
    .slice(0, n)
    .map(({ item }) => item)
}

function StartPrompts({ busy, onPick }: { busy: boolean; onPick: (text: string) => void }) {
  const { t } = useTranslation()
  const locale = useLocale()
  const [keys] = useState(() => pickExamples(EXAMPLE_KEYS, 3))
  const items = keys.map((k) => ({ id: k, label: t(`voice.examples.${k}`) }))
  return (
    <div>
      <AgentLabel icon={MessageCircle}>{t('voice.examples.title')}</AgentLabel>
      <div className="mt-3">
        <ChoiceList
          items={items}
          busy={busy}
          lang={locale}
          onPick={(id) => onPick(items.find((i) => i.id === id)?.label ?? '')}
        />
      </div>
    </div>
  )
}

function QuestionBlock({
  question,
  busy,
  onAnswer,
}: {
  question: NonNullable<VoiceReply['question']>
  busy: boolean
  onAnswer: (optionId: string) => void
}) {
  const { t } = useTranslation()
  const locale = useLocale()
  return (
    <AgentBlock>
      <AgentLabel icon={CircleHelp}>{t('voice.question.title')}</AgentLabel>
      <p className="mt-2 text-xl" lang={locale}>
        {pick(question.text, locale)}
      </p>
      <div className="mt-4">
        <ChoiceList
          items={question.options.map((o) => ({ id: o.id, label: pick(o.text, locale) }))}
          busy={busy}
          lang={locale}
          onPick={onAnswer}
        />
      </div>
      <p className="mt-3 text-sm text-muted">{t('voice.question.orSpeak')}</p>
    </AgentBlock>
  )
}

// ------------------------------------------------------------------------------------- composer
const WAVES = 3

function clock(total: number, locale: 'bn' | 'en'): string {
  const m = Math.floor(total / 60)
  const s = total % 60
  return `${formatNumber(m, locale)}:${s < 10 ? formatNumber(0, locale) : ''}${formatNumber(s, locale)}`
}

/** The mic: breathes softly when idle, its rings follow the real voice level while listening. */
function MicControl({
  recording,
  processing,
  disabled,
  label,
  onPress,
  getLevel,
  onHeard,
}: {
  recording: boolean
  processing: boolean
  disabled: boolean
  label: string
  onPress: () => void
  getLevel: () => number
  onHeard: (heard: boolean) => void
}) {
  const { reduced, loopsAllowed } = useMotionPolicy()
  const rings = useRef<(HTMLSpanElement | null)[]>([])

  useEffect(() => {
    if (!recording) return
    let frame = 0
    let smooth = 0
    let heard: boolean | undefined
    const tick = () => {
      smooth = smooth * 0.8 + getLevel() * 0.2
      rings.current.forEach((ring, i) => {
        if (!ring) return
        ring.style.opacity = String(Math.min(0.6, 0.06 + smooth * (0.7 - i * 0.18)))
        ring.style.transform = reduced ? '' : `scale(${1 + smooth * (0.22 + i * 0.18)})`
      })
      const now = heard === true || smooth > 0.1 // once the farmer speaks, say how to stop
      if (now !== heard) {
        heard = now
        onHeard(now)
      }
      frame = requestAnimationFrame(tick)
    }
    frame = requestAnimationFrame(tick)
    const ringEls = rings.current
    return () => {
      cancelAnimationFrame(frame)
      ringEls.forEach((ring) => {
        if (!ring) return
        ring.style.opacity = ''
        ring.style.transform = ''
      })
    }
  }, [recording, reduced, getLevel, onHeard])

  return (
    <button
      type="button"
      aria-label={label}
      disabled={disabled}
      onClick={onPress}
      className="group relative grid h-24 w-24 shrink-0 place-items-center rounded-full disabled:cursor-not-allowed sm:h-28 sm:w-28"
    >
      {Array.from({ length: WAVES }, (_, i) => (
        <span
          key={i}
          ref={(el) => {
            rings.current.splice(i, 1, el)
          }}
          aria-hidden="true"
          className={cn(
            'absolute inset-2 rounded-full border border-[color-mix(in_srgb,var(--primary)_55%,transparent)] bg-[color-mix(in_srgb,var(--primary)_6%,transparent)] opacity-0',
            !recording && 'hidden',
          )}
        />
      ))}
      {!recording && !processing ? (
        <span
          aria-hidden="true"
          className={cn(
            'absolute inset-1 rounded-full border border-[color-mix(in_srgb,var(--primary)_35%,transparent)] transition-transform duration-slow ease-standard motion-ok:group-hover:scale-110',
            loopsAllowed && 'motion-ok:animate-breathe',
          )}
        />
      ) : null}
      {processing ? (
        <svg
          viewBox="0 0 100 100"
          aria-hidden="true"
          className="absolute inset-0 motion-ok:animate-spin motion-ok:[animation-duration:1.6s]"
        >
          <circle
            cx="50"
            cy="50"
            r="46"
            fill="none"
            strokeWidth="2.5"
            strokeLinecap="round"
            strokeDasharray="72 217"
            className="stroke-primary"
          />
        </svg>
      ) : null}
      <span
        aria-hidden="true"
        className={cn(
          'relative grid h-20 w-20 place-items-center rounded-full text-primary-on shadow-[0_10px_24px_-10px_color-mix(in_srgb,var(--primary)_60%,transparent),inset_0_1px_0_color-mix(in_srgb,var(--surface)_45%,transparent)] transition-[transform,box-shadow] duration-base ease-standard',
          'bg-[radial-gradient(circle_at_32%_26%,color-mix(in_srgb,var(--primary-hover)_72%,var(--text)),color-mix(in_srgb,var(--primary)_62%,var(--text)))]',
          !disabled && 'motion-ok:group-hover:scale-[1.04] motion-ok:group-active:scale-95',
          disabled && !recording && 'opacity-60',
        )}
      >
        {recording ? (
          <Square className="h-7 w-7 fill-current" strokeWidth={1.75} aria-hidden="true" />
        ) : (
          <Mic className="h-8 w-8" strokeWidth={1.75} aria-hidden="true" />
        )}
      </span>
    </button>
  )
}

function Composer({
  mic,
  processing,
  seconds,
  maxSeconds,
  busy,
  textRef,
  photo,
  onPhoto,
  onMic,
  onStop,
  onCancel,
  onText,
  getLevel,
  autoRead,
  onAutoRead,
  noVoice,
}: {
  mic: MicState
  processing: boolean
  seconds: number
  maxSeconds: number
  busy: boolean
  textRef: React.RefObject<HTMLTextAreaElement>
  photo: Blob | undefined
  onPhoto: (photo: Blob | undefined) => void
  onMic: () => void
  onStop: () => void
  onCancel: () => void
  onText: (text: string) => void
  getLevel: () => number
  /** undefined: this phone cannot speak, so no switch is shown */
  autoRead: boolean | undefined
  onAutoRead: () => void
  /** the phone speaks, but has no Bangla voice: say how to add one */
  noVoice: boolean
}) {
  const { t } = useTranslation()
  const locale = useLocale()
  const [text, setText] = useState('')
  const [heard, setHeard] = useState(false)
  const textId = useId()
  const photoId = useId()
  const recording = mic === 'recording'
  const preview = useMemo(() => (photo ? URL.createObjectURL(photo) : undefined), [photo])
  useEffect(() => () => (preview ? URL.revokeObjectURL(preview) : undefined), [preview])

  const title = recording
    ? t('voice.mic.listening')
    : processing
      ? t('voice.turn.understanding')
      : t('voice.card')
  return (
    <div className={cn(GLASS, 'flex flex-col p-4 sm:p-8')}>
      <Sheen />
      <div className="relative flex flex-col items-center gap-3 text-center sm:flex-row sm:gap-6 sm:text-start">
        <MicControl
          recording={recording}
          processing={processing && !recording}
          disabled={busy && !recording}
          label={recording ? t('voice.mic.stop') : t('voice.mic.start')}
          onPress={recording ? onStop : onMic}
          getLevel={getLevel}
          onHeard={setHeard}
        />
        <div className="min-w-0 space-y-1">
          <h2 className="text-lg font-medium sm:text-xl" aria-live="polite">
            {title}
          </h2>
          {recording ? (
            <>
              <p className="text-lg">
                {heard ? t('voice.mic.tapToStop') : t('voice.mic.speakNow')}
              </p>
              <p className="flex flex-wrap items-center justify-center gap-x-3 text-sm text-muted sm:justify-start">
                <span className="tabular-nums" role="timer">
                  {clock(seconds, locale)} / {clock(maxSeconds, locale)}
                </span>
                <Button variant="link" size="sm" className="text-muted" onClick={onCancel}>
                  {t('voice.mic.cancel')}
                </Button>
              </p>
            </>
          ) : processing ? null : (
            <>
              <p className="text-lg">{t('voice.mic.start')}</p>
              <p className="text-sm text-muted">
                {t('voice.mic.limit', { seconds: formatNumber(maxSeconds, locale) })}
              </p>
            </>
          )}
        </div>
      </div>

      <form
        className="relative mt-5 space-y-3 border-t border-[color-mix(in_srgb,var(--text)_10%,transparent)] pt-6"
        onSubmit={(e) => {
          e.preventDefault()
          const value = text.trim()
          if (!value || busy) return
          onText(value)
          setText('')
        }}
      >
        <label htmlFor={textId} className="block text-sm font-medium text-muted">
          {t('voice.text.label')}
        </label>
        <Textarea
          id={textId}
          ref={textRef}
          value={text}
          rows={2}
          maxLength={1000}
          placeholder={t('voice.text.placeholder')}
          onChange={(e) => setText(e.target.value)}
          lang="bn"
          className="min-h-20 resize-none border-[color-mix(in_srgb,var(--text)_14%,transparent)] bg-[color-mix(in_srgb,var(--bg)_45%,transparent)] transition-[border-color,box-shadow,background-color] duration-base ease-standard placeholder:text-muted focus-visible:border-primary"
        />
        <div className="flex flex-wrap items-center justify-between gap-3">
          {photo ? (
            <div className="flex min-w-0 items-center gap-3">
              {preview ? (
                <img
                  src={preview}
                  alt={t('voice.photo.alt')}
                  className="h-12 w-12 shrink-0 rounded-md border border-[color-mix(in_srgb,var(--text)_14%,transparent)] object-cover"
                />
              ) : null}
              <span className="text-sm">{t('voice.photo.added')}</span>
              <Button variant="ghost" size="sm" onClick={() => onPhoto(undefined)}>
                <X className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
                {t('voice.photo.remove')}
              </Button>
            </div>
          ) : (
            <label
              htmlFor={photoId}
              className="group inline-flex min-h-11 cursor-pointer items-center gap-2 rounded-md px-3 font-medium text-muted transition-colors duration-base ease-standard focus-within:ring-2 focus-within:ring-primary hover:bg-[color-mix(in_srgb,var(--primary)_10%,transparent)] hover:text-text"
            >
              <ImagePlus
                className="h-5 w-5 transition-transform duration-base ease-standard motion-ok:group-hover:-rotate-6"
                strokeWidth={1.75}
                aria-hidden="true"
              />
              {t('voice.photo.add')}
            </label>
          )}
          <input
            id={photoId}
            type="file"
            accept="image/*"
            className="sr-only"
            disabled={busy}
            onChange={(e) => {
              const file = e.target.files?.[0]
              e.target.value = ''
              if (file) void compressPhoto(file).then(onPhoto, () => onPhoto(undefined))
            }}
          />
          <Button
            type="submit"
            className={cn('group ms-auto', GOLD)}
            disabled={busy || !text.trim()}
          >
            <Send
              className="h-5 w-5 transition-transform duration-base ease-standard motion-ok:group-hover:-translate-y-0.5 motion-ok:group-hover:translate-x-0.5"
              strokeWidth={1.75}
              aria-hidden="true"
            />
            {t('voice.text.send')}
          </Button>
        </div>
      </form>
      {noVoice ? (
        <p className="relative mt-4 flex items-start gap-2 text-sm text-muted">
          <VolumeX className="mt-0.5 h-4 w-4 shrink-0" strokeWidth={1.75} aria-hidden="true" />
          {t('voice.read.noVoice')}
        </p>
      ) : null}
      {autoRead === undefined ? null : (
        <button
          type="button"
          role="switch"
          aria-checked={autoRead}
          onClick={onAutoRead}
          className="relative mt-4 flex min-h-11 items-center gap-3 self-start rounded-md px-2 text-sm text-muted transition-colors duration-base ease-standard hover:text-text"
        >
          {autoRead ? (
            <Volume2 className="h-5 w-5 text-primary" strokeWidth={1.75} aria-hidden="true" />
          ) : (
            <VolumeX className="h-5 w-5" strokeWidth={1.75} aria-hidden="true" />
          )}
          {t('voice.read.auto')}
          <span
            aria-hidden="true"
            className={cn(
              'relative h-6 w-10 rounded-full border transition-colors duration-base ease-standard',
              autoRead
                ? 'border-primary bg-primary'
                : 'border-[color-mix(in_srgb,var(--text)_20%,transparent)] bg-[color-mix(in_srgb,var(--bg)_45%,transparent)]',
            )}
          >
            <span
              className={cn(
                'absolute start-0 top-0.5 h-4 w-4 rounded-full bg-surface shadow-xs transition-transform duration-base ease-standard',
                autoRead ? 'translate-x-5' : 'translate-x-0.5',
              )}
            />
          </span>
        </button>
      )}
    </div>
  )
}

// ------------------------------------------------------------------------------------- turns
function TurnView({
  turn,
  previous,
  conversation,
}: {
  turn: VoiceTurn
  previous: VoiceTurn[]
  conversation: VoiceConversation | undefined
}) {
  const { t } = useTranslation()
  const locale = useLocale()
  let said: string | null = turn.transcript
  let label = turn.input_kind === 'audio' ? t('voice.turn.said') : t('voice.turn.typed')
  if (turn.input_kind === 'answer') {
    const asked = [...previous].reverse().find((p) => p.reply?.action === 'ask')?.reply?.question
    // the server echoes the tapped option's Bangla text; show it in the screen's language
    const option = asked?.options.find((o) => o.text.bn === turn.transcript)
    said = option ? pick(option.text, locale) : turn.transcript
    label = t('voice.turn.answered')
  }
  return (
    <div className="space-y-4">
      <div className="ms-auto w-fit max-w-[85%] rounded-lg rounded-se-sm border border-border bg-surface px-4 py-3 shadow-xs">
        {said ? (
          <>
            <p className="text-sm text-muted">{label}</p>
            <p className="mt-1 text-lg" lang="bn">
              {said}
            </p>
            {turn.input_kind === 'audio' ? (
              <p className="mt-2 text-sm text-muted">{t('voice.turn.heardWrong')}</p>
            ) : null}
          </>
        ) : (
          <p className="text-sm text-muted">{t('voice.turn.photo')}</p>
        )}
      </div>
      {turn.status === 'failed' ? (
        <AgentBlock>
          <AgentLabel icon={CircleAlert}>
            {t(`voice.error.${turn.error_code ?? 'failed'}`, {
              defaultValue: t('voice.error.failed'),
            })}
          </AgentLabel>
          {turn.error_code === 'llm_unavailable' || turn.error_code === 'cap_reached' ? (
            <OfficerHelpCard
              region={conversation?.region_code ?? savedRegion()}
              conversation={conversation}
            />
          ) : null}
        </AgentBlock>
      ) : null}
      {turn.status === 'done' && turn.reply ? (
        <ReplyView reply={turn.reply} turn={turn} conversation={conversation} />
      ) : null}
    </div>
  )
}

function ReplyView({
  reply,
  turn,
  conversation,
}: {
  reply: VoiceReply
  turn: VoiceTurn
  conversation: VoiceConversation | undefined
}) {
  const { t } = useTranslation()
  const locale = useLocale()
  const region = conversation?.region_code ?? savedRegion()
  switch (reply.action) {
    case 'ask':
      return null // the open question is shown as buttons in the composer
    case 'advise': {
      if (reply.disease === 'healthy') {
        return (
          <AgentBlock>
            <AgentLabel icon={Leaf} className="text-success">
              {t('voice.advice.healthy')}
            </AgentLabel>
            <p className="mt-2 text-sm text-muted">{t('cg.result.aiNote')}</p>
          </AgentBlock>
        )
      }
      const name = (locale === 'bn' ? reply.disease_bn : reply.disease_en) ?? reply.disease ?? ''
      const intro = t(`voice.advice.${reply.basis ?? 'words'}`, { name })
      const advice = reply.advice
      return (
        <AgentBlock>
          <p className="text-2xl font-medium">{intro}</p>
          {reply.basis === 'words' ? (
            <p className="mt-2 text-muted">{t('voice.advice.wordsHint')}</p>
          ) : null}
          <p className="mt-2 text-sm text-muted">
            {t(reply.basis === 'photo' ? 'cg.result.aiNote' : 'voice.advice.aiNoteWords')}
          </p>
          <div className="mt-4 space-y-4">
            {advice ? (
              <AdviceCard
                advice={advice}
                source={reply.advice_source ?? 'none'}
                listenClassName={STRAW}
                readText={[intro, advice.summary_bn, ...advice.steps_bn, advice.safety_bn].join(
                  '। ',
                )}
              />
            ) : (
              <p>{t('cg.result.noAdvice')}</p>
            )}
            <CitationsCard citations={turn.citations} />
          </div>
        </AgentBlock>
      )
    }
    case 'not_sure': {
      const body = t(`voice.notSure.${reply.reason}`, {
        defaultValue: t('voice.notSure.need_more_info'),
      })
      return (
        <AgentBlock>
          <AgentLabel icon={CircleHelp}>{t('notSure.title')}</AgentLabel>
          <p className="mt-2 text-lg">{body}</p>
          <div className="mt-3 flex flex-wrap gap-2">
            <ListenButton text={body} className={STRAW} />
            <Button asChild variant="outline" size="sm">
              <Link to="/app/scan">{t('cg.scan.camera')}</Link>
            </Button>
          </div>
        </AgentBlock>
      )
    }
    case 'escalate': {
      const body = reply.message ? pick(reply.message, locale) : t('voice.escalate.human_requested')
      const urgent = reply.reason === 'risk_words'
      return (
        <AgentBlock urgent={urgent}>
          <AgentLabel
            icon={urgent ? ShieldAlert : UserRound}
            className={urgent ? 'text-danger' : undefined}
          >
            {t('voice.escalate.title')}
          </AgentLabel>
          <p className="mt-2 text-lg">{body}</p>
          <div className="mt-3">
            <ListenButton text={body} className={STRAW} />
          </div>
          <OfficerHelpCard region={region} conversation={conversation} />
        </AgentBlock>
      )
    }
    case 'out_of_scope':
      return (
        <AgentBlock>
          <p className="text-lg">
            {reply.message ? pick(reply.message, locale) : t('voice.outOfScope.not_rice')}
          </p>
        </AgentBlock>
      )
    default:
      return null
  }
}

// ------------------------------------------------------------------------------------- help
/** Plain-text summary for sharing: the identified disease and advice steps only. Never the
 * farmer's words, name or phone number. */
export function buildSummary(
  conversation: VoiceConversation | undefined,
  t: (key: string) => string,
): string {
  const advised = [...(conversation?.turns ?? [])]
    .reverse()
    .find((x) => x.reply?.action === 'advise' && x.reply.disease !== 'healthy')?.reply
  const lines = [t('voice.help.summaryHeading')]
  if (advised?.disease_bn) {
    lines.push(advised.disease_bn)
    if (advised.advice) lines.push(advised.advice.summary_bn, ...advised.advice.steps_bn)
  } else {
    lines.push(t('voice.help.summaryNone'))
  }
  return lines.join('\n')
}

function OfficerHelpCard({
  region,
  conversation,
}: {
  region: string
  conversation: VoiceConversation | undefined
}) {
  const { t } = useTranslation()
  const locale = useLocale()
  const help = useHelpContacts(region)
  const [preview, setPreview] = useState(false)
  const [copied, setCopied] = useState(false)
  const summary = buildSummary(conversation, t)

  const share = async () => {
    try {
      if (typeof navigator.share === 'function') await navigator.share({ text: summary })
      else {
        await navigator.clipboard.writeText(summary)
        setCopied(true)
      }
    } catch {
      // the farmer closed the share sheet: nothing to do
    } finally {
      setPreview(false)
    }
  }

  return (
    <div className="mt-4 rounded-lg border border-border bg-surface p-4 shadow-xs">
      <AgentLabel icon={Phone} className="text-text">
        {t('voice.help.title')}
      </AgentLabel>
      {help.data?.callCentre ? (
        <div className="mt-3 grid gap-2">
          <Button asChild size="lg">
            <a href={`tel:${help.data.callCentre.number}`}>
              <Phone className="h-5 w-5" strokeWidth={1.75} aria-hidden="true" />
              {t('voice.help.call', { name: t('voice.help.callCentre') })}
            </a>
          </Button>
          <p className="text-sm text-muted">{pick(help.data.callCentre.hours, locale)}</p>
        </div>
      ) : (
        <p className="mt-2 text-sm text-muted">{t('voice.help.noNumber')}</p>
      )}
      <p className="mt-2">{help.data ? pick(help.data.guidance, locale) : t('cg.office.body')}</p>
      <Button className="mt-3" variant="outline" size="sm" onClick={() => setPreview(true)}>
        <Share2 className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
        {t('voice.help.share')}
      </Button>
      {copied ? (
        <p className="mt-2 text-sm" role="status">
          {t('voice.help.copied')}
        </p>
      ) : null}
      <Sheet
        open={preview}
        onOpenChange={setPreview}
        title={t('voice.help.previewTitle')}
        description={t('voice.help.previewNote')}
      >
        <pre className="whitespace-pre-wrap rounded-md bg-surface-2 p-4 font-sans" lang="bn">
          {summary}
        </pre>
        <Button className="mt-4" size="xl-farmer" onClick={() => void share()}>
          <Share2 className="h-5 w-5" strokeWidth={1.75} aria-hidden="true" />
          {t('voice.help.confirmShare')}
        </Button>
      </Sheet>
    </div>
  )
}

// ------------------------------------------------------------------------------------- consent
function ConsentSheet({
  open,
  onOpenChange,
  onAgree,
  onLater,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  onAgree: () => Promise<void>
  onLater: () => void
}) {
  const { t } = useTranslation()
  const locale = useLocale()
  const [consent, setConsent] = useState<{ title: string; body: string }>()
  const [saving, setSaving] = useState(false)
  useEffect(() => {
    if (!open || consent) return
    void voiceApi
      .consent()
      .then((c) => setConsent({ title: pick(c.title, locale), body: pick(c.body, locale) }))
  }, [open, consent, locale])
  return (
    <Sheet
      open={open}
      onOpenChange={onOpenChange}
      title={consent?.title ?? t('voice.entry')}
      dismissible={!saving}
    >
      <p className="text-lg" lang={locale}>
        {consent?.body ?? '…'}
      </p>
      <div className="mt-4 grid gap-2">
        <Button
          size="xl-farmer"

          loading={saving}
          disabled={!consent}
          onClick={() => {
            setSaving(true)
            void onAgree().finally(() => setSaving(false))
          }}
        >
          {t('voice.consent.agree')}
        </Button>
        <Button variant="outline" size="lg" onClick={onLater}>
          {t('voice.consent.later')}
        </Button>
      </div>
    </Sheet>
  )
}

// ------------------------------------------------------------------------------------- notices
function NoticeView({ notice }: { notice: Notice }) {
  const { t } = useTranslation()
  if (notice.kind === 'queued' || notice.kind === 'queueFull') {
    return (
      <AgentBlock>
        <p className="text-muted">
          {t(notice.kind === 'queued' ? 'voice.turn.queuedOffline' : 'voice.turn.queueFull')}
        </p>
      </AgentBlock>
    )
  }
  const message =
    notice.kind === 'mic'
      ? t(`voice.mic.${notice.code}`)
      : t(`voice.error.${notice.code}`, { defaultValue: t('voice.error.generic') })
  return (
    <div className="flex items-start gap-3 rounded-lg border border-border bg-surface px-4 py-3 shadow-xs">
      <CircleAlert
        className="mt-1 h-5 w-5 shrink-0 text-warning"
        strokeWidth={1.75}
        aria-hidden="true"
      />
      <div>
        <p className="font-medium">{message}</p>
        {notice.kind === 'mic' && notice.code === 'denied' ? (
          <p className="mt-1 text-sm text-muted">{t('voice.mic.deniedHint')}</p>
        ) : null}
        {notice.kind === 'error' && notice.requestId ? (
          <p className="mt-1 font-mono text-xs text-muted">{notice.requestId}</p>
        ) : null}
      </div>
    </div>
  )
}

export default VoicePage
