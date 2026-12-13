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
  X,
  type LucideIcon,
} from 'lucide-react'
import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { SimulatedBadge } from '../../components/ui/badge'
import { Button } from '../../components/ui/button'
import { Textarea } from '../../components/ui/input'
import { ConfirmDialog, Sheet } from '../../components/ui/modal'
import { EmptyState, ErrorState, SkeletonCard } from '../../components/ui/states'
import { AdviceCard, CitationsCard, ListenButton } from '../../features/scans/AdviceViews'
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
  const { t } = useTranslation()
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
  useEffect(() => {
    if (pendingId && poll.data && isFinished(poll.data)) void refresh(poll.data.conversation_id)
  }, [pendingId, poll.data, refresh])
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
    if (cfg.server_stt && micSupported()) {
      try {
        recording.current = await startRecording(
          cfg.max_seconds,
          cfg.audio_types,
          cfg.segment_seconds,
        )
        setMic('recording')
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

  const deleteAll = async () => {
    if (!id) return
    setDeleting(true)
    try {
      await voiceApi.deleteConversation(id)
      for (const item of await voiceOutbox.list()) {
        if (item.conversationId === id) await voiceOutbox.remove(item.key)
      }
      client.removeQueries({ queryKey: voiceKeys.conversation(id) })
      navigate('/app', { replace: true })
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
    <section className="mx-auto max-w-6xl">
      <header className="mb-8 flex items-start justify-between gap-4">
        <div className="space-y-2">
          <h1>{t('voice.title')}</h1>
          <p className="text-muted">{t('voice.intro')}</p>
          {scanId || conv?.scan_id ? (
            <p className="flex items-center gap-2 text-sm text-muted">
              <ImageIcon className="h-4 w-4 shrink-0" strokeWidth={1.75} aria-hidden="true" />
              {t('voice.withPhoto')}
            </p>
          ) : null}
        </div>
        {conv?.synthetic ? <SimulatedBadge /> : null}
      </header>

      <div className="grid gap-8 lg:grid-cols-[minmax(0,1fr)_22rem] lg:items-start lg:gap-12">
        <div className="min-w-0 space-y-8">
          {id && conversation.isPending ? <SkeletonCard /> : null}
          {!id && turns.length === 0 ? (
            <StartPrompts busy={busy} onPick={(text) => void send({ text })} />
          ) : null}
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
            {waiting || mic === 'sending' || poll.gaveUp ? (
              <AgentBlock>
                <p className="text-muted">
                  {poll.gaveUp
                    ? t('voice.turn.slow')
                    : mic === 'sending'
                      ? t('voice.turn.sending')
                      : t('voice.turn.thinking')}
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

          {closed ? (
            <Button asChild size="xl-farmer" className={INK}>
              <Link to="/app/ask">{t('voice.newQuestion')}</Link>
            </Button>
          ) : null}
        </div>

        <aside className="space-y-6 lg:sticky lg:top-28">
          {closed ? null : (
            <Composer
              mic={mic}
              seconds={seconds}
              maxSeconds={config.data.max_seconds}
              busy={busy}
              textRef={textRef}
              photo={!!photo}
              onPhoto={setPhoto}
              onMic={() => void startMic()}
              onStop={stopMic}
              onCancel={cancelMic}
              onText={(text) => void send({ text })}
            />
          )}

          <footer className="space-y-2 px-1 text-sm text-muted">
            <p>
              {t('voice.retention', { days: formatNumber(config.data.retention_days, locale) })}
            </p>
            {config.data.consent_granted ? (
              <p className="flex flex-wrap items-center gap-x-2">
                <span>{t('voice.consent.granted')}</span>
                <Button
                  variant="link"
                  size="sm"
                  className="text-accent hover:text-text"
                  onClick={() => void withdrawConsent()}
                >
                  {t('voice.consent.withdraw')}
                </Button>
              </p>
            ) : null}
            {id ? (
              <div className="flex flex-wrap gap-2 pt-2">
                {closed ? null : (
                  <Button asChild variant="outline" size="sm">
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
        </aside>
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
        onConfirm={() => void deleteAll()}
        loading={deleting}
      />
    </section>
  )
}

// ------------------------------------------------------------------------------------- palette
// Ink and rice straw instead of the app's paddy green: the speak button and main actions are ink,
// the agent's margin rule, the recording ring and soft actions are straw (the `accent` token).
const INK = 'bg-text text-surface hover:bg-muted'
const STRAW = 'bg-accent-bg text-accent hover:bg-accent-bg hover:text-text'

// ------------------------------------------------------------------------------------- layout
/** The agent's side of the talk hangs off one straw-coloured margin rule, like a khata's margin. */
function AgentBlock({ children, urgent = false }: { children: ReactNode; urgent?: boolean }) {
  return (
    <div className={cn('border-s-2 ps-5', urgent ? 'border-danger' : 'border-accent')}>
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
    <ul className="divide-y divide-border overflow-hidden rounded-lg border border-border bg-surface shadow-xs">
      {items.map((item) => (
        <li key={item.id}>
          <button
            type="button"
            disabled={busy}
            onClick={() => onPick(item.id)}
            lang={lang}
            className="group flex min-h-14 w-full items-center justify-between gap-3 px-5 py-3 text-start text-lg transition-colors duration-fast ease-standard hover:bg-accent-bg disabled:cursor-not-allowed disabled:opacity-50"
          >
            {item.label}
            <ChevronRight
              className="h-5 w-5 shrink-0 text-muted transition-colors duration-fast ease-standard group-hover:text-accent rtl:rotate-180"
              strokeWidth={1.75}
              aria-hidden="true"
            />
          </button>
        </li>
      ))}
    </ul>
  )
}

function StartPrompts({ busy, onPick }: { busy: boolean; onPick: (text: string) => void }) {
  const { t } = useTranslation()
  const locale = useLocale()
  const items = (['a', 'b', 'c'] as const).map((k) => ({
    id: k,
    label: t(`voice.examples.${k}`),
  }))
  return (
    <AgentBlock>
      <AgentLabel icon={MessageCircle}>{t('voice.examples.title')}</AgentLabel>
      <div className="mt-4">
        <ChoiceList
          items={items}
          busy={busy}
          lang={locale}
          onPick={(id) => onPick(items.find((i) => i.id === id)?.label ?? '')}
        />
      </div>
    </AgentBlock>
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
const RING = 2 * Math.PI * 46

function Composer({
  mic,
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
}: {
  mic: MicState
  seconds: number
  maxSeconds: number
  busy: boolean
  textRef: React.RefObject<HTMLTextAreaElement>
  photo: boolean
  onPhoto: (photo: Blob | undefined) => void
  onMic: () => void
  onStop: () => void
  onCancel: () => void
  onText: (text: string) => void
}) {
  const { t } = useTranslation()
  const locale = useLocale()
  const [text, setText] = useState('')
  const textId = useId()
  const photoId = useId()
  const recording = mic === 'recording'
  // the ring shows real recording time against the limit, never a fake level
  const used = Math.min(seconds / Math.max(maxSeconds, 1), 1)
  return (
    <div className="rounded-xl border border-border bg-surface shadow-sm">
      <div className="flex flex-col items-center gap-2 px-6 pb-6 pt-8">
        <button
          type="button"
          disabled={busy && !recording}
          onClick={recording ? onStop : onMic}
          className="group flex flex-col items-center gap-4 rounded-lg p-2 disabled:cursor-not-allowed disabled:opacity-50"
        >
          <span className="relative grid h-32 w-32 place-items-center">
            <svg viewBox="0 0 100 100" className="absolute inset-0 -rotate-90" aria-hidden="true">
              <circle
                cx="50"
                cy="50"
                r="46"
                fill="none"
                strokeWidth="2"
                className="stroke-accent-bg"
              />
              {recording ? (
                <circle
                  cx="50"
                  cy="50"
                  r="46"
                  fill="none"
                  strokeWidth="3"
                  strokeLinecap="round"
                  strokeDasharray={RING}
                  strokeDashoffset={RING * (1 - used)}
                  className="stroke-accent transition-[stroke-dashoffset] duration-slow ease-standard"
                />
              ) : null}
            </svg>
            <span
              className={cn(
                'grid h-24 w-24 place-items-center rounded-full shadow-md transition-[background-color,transform] duration-fast ease-standard motion-ok:group-active:scale-95',
                recording ? 'bg-accent text-surface' : 'bg-text text-surface group-hover:bg-muted',
              )}
            >
              {recording ? (
                <Square className="h-8 w-8 fill-current" strokeWidth={1.75} aria-hidden="true" />
              ) : (
                <Mic className="h-10 w-10" strokeWidth={1.75} aria-hidden="true" />
              )}
            </span>
          </span>
          <span className="text-button-lg font-medium text-text">
            {recording ? t('voice.mic.stop') : t('voice.mic.start')}
          </span>
        </button>
        {recording ? (
          <>
            <p className="tabular-nums text-muted" role="timer">
              {t('voice.mic.recording', { seconds: formatNumber(seconds, locale) })}
            </p>
            <Button variant="ghost" size="sm" onClick={onCancel}>
              {t('voice.mic.cancel')}
            </Button>
          </>
        ) : (
          <p className="text-center text-sm text-muted">
            {t('voice.mic.limit', { seconds: formatNumber(maxSeconds, locale) })}
          </p>
        )}
      </div>

      <form
        className="space-y-3 border-t border-border px-6 py-6"
        onSubmit={(e) => {
          e.preventDefault()
          const value = text.trim()
          if (!value || busy) return
          onText(value)
          setText('')
        }}
      >
        <label htmlFor={textId} className="block font-medium">
          {t('voice.text.label')}
        </label>
        <Textarea
          id={textId}
          ref={textRef}
          value={text}
          maxLength={1000}
          placeholder={t('voice.text.placeholder')}
          onChange={(e) => setText(e.target.value)}
          lang="bn"
        />
        {photo ? (
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <ImageIcon
              className="h-4 w-4 shrink-0 text-accent"
              strokeWidth={1.75}
              aria-hidden="true"
            />
            <span>{t('voice.photo.added')}</span>
            <Button variant="ghost" size="sm" onClick={() => onPhoto(undefined)}>
              <X className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
              {t('voice.photo.remove')}
            </Button>
          </div>
        ) : null}
        <div className="flex flex-wrap items-center justify-between gap-2">
          {photo ? (
            <span />
          ) : (
            <label
              htmlFor={photoId}
              className="inline-flex min-h-11 cursor-pointer items-center gap-2 rounded-md px-3 font-medium text-muted transition-colors duration-fast ease-standard focus-within:ring-2 focus-within:ring-accent hover:bg-accent-bg hover:text-text"
            >
              <ImagePlus className="h-5 w-5" strokeWidth={1.75} aria-hidden="true" />
              {t('voice.photo.add')}
            </label>
          )}
          <input
            id={photoId}
            type="file"
            accept="image/*"
            capture="environment"
            className="sr-only"
            disabled={busy}
            onChange={(e) => {
              const file = e.target.files?.[0]
              e.target.value = ''
              if (file) void compressPhoto(file).then(onPhoto, () => onPhoto(undefined))
            }}
          />
          <Button type="submit" className={STRAW} disabled={busy || !text.trim()}>
            <Send className="h-5 w-5" strokeWidth={1.75} aria-hidden="true" />
            {t('voice.text.send')}
          </Button>
        </div>
      </form>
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
          <Button asChild size="lg" className={INK}>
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
        <Button className={cn('mt-4', INK)} size="xl-farmer" onClick={() => void share()}>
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
          className={INK}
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
