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
  CircleHelp,
  ImagePlus,
  Leaf,
  Mic,
  Phone,
  Send,
  Share2,
  ShieldAlert,
  Square,
  Trash2,
  UserRound,
  X,
} from 'lucide-react'
import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { SimulatedBadge } from '../../components/ui/badge'
import { Button } from '../../components/ui/button'
import { Card, CardTitle } from '../../components/ui/card'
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
    <section className="space-y-5">
      <div className="flex items-center justify-between gap-2">
        <h1>{t('voice.title')}</h1>
        {conv?.synthetic ? <SimulatedBadge /> : null}
      </div>
      <p className="text-muted">{t('voice.intro')}</p>
      {scanId || conv?.scan_id ? (
        <p className="text-sm text-muted">{t('voice.withPhoto')}</p>
      ) : null}

      {id && conversation.isPending ? <SkeletonCard /> : null}
      <h2 className="sr-only">{t('voice.thread')}</h2>
      <ol className="space-y-4" aria-label={t('voice.thread')}>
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

      <div aria-live="polite" role="status" className="space-y-2">
        {waiting ? <p className="font-medium">{t('voice.turn.thinking')}</p> : null}
        {mic === 'sending' ? <p className="font-medium">{t('voice.turn.sending')}</p> : null}
        {poll.gaveUp ? <p className="font-medium">{t('voice.turn.slow')}</p> : null}
        {notice ? <NoticeView notice={notice} /> : null}
      </div>

      {closed ? (
        <Button asChild size="xl-farmer">
          <Link to="/app/ask">{t('voice.newQuestion')}</Link>
        </Button>
      ) : (
        <Composer
          question={openQuestion}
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
          onAnswer={(option) => void send({ answerOptionId: option })}
        />
      )}

      <p className="text-sm text-muted">
        {t('voice.retention', { days: formatNumber(config.data.retention_days, locale) })}
      </p>
      {config.data.consent_granted ? (
        <div className="flex flex-wrap items-center gap-2 text-sm text-muted">
          <span>{t('voice.consent.granted')}</span>
          <Button variant="link" size="sm" onClick={() => void withdrawConsent()}>
            {t('voice.consent.withdraw')}
          </Button>
        </div>
      ) : null}
      {id ? (
        <div className="flex flex-wrap gap-2">
          {closed ? null : (
            <Button asChild variant="outline">
              <Link to="/app/ask">{t('voice.newQuestion')}</Link>
            </Button>
          )}
          <Button variant="outline" onClick={() => setDeleteOpen(true)}>
            <Trash2 className="h-5 w-5" aria-hidden="true" />
            {t('voice.delete.button')}
          </Button>
        </div>
      ) : null}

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

// ------------------------------------------------------------------------------------- composer
function Composer({
  question,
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
  onAnswer,
}: {
  question: VoiceReply['question']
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
  onAnswer: (optionId: string) => void
}) {
  const { t } = useTranslation()
  const locale = useLocale()
  const [text, setText] = useState('')
  const textId = useId()
  const photoId = useId()
  return (
    <div className="space-y-4">
      {question ? (
        <Card className="border-primary">
          <CardTitle>{t('voice.question.title')}</CardTitle>
          <p className="mt-2 text-lg" lang={locale}>
            {pick(question.text, locale)}
          </p>
          <div className="mt-3 grid gap-2">
            {question.options.map((o) => (
              <Button
                key={o.id}
                variant="secondary"
                size="lg"
                disabled={busy}
                onClick={() => onAnswer(o.id)}
              >
                {pick(o.text, locale)}
              </Button>
            ))}
          </div>
          <p className="mt-3 text-sm text-muted">{t('voice.question.orSpeak')}</p>
        </Card>
      ) : null}

      {mic === 'recording' ? (
        <div className="space-y-2">
          <p className="text-center text-lg font-semibold" role="timer">
            {t('voice.mic.recording', { seconds: formatNumber(seconds, locale) })}
          </p>
          <Button size="xl-farmer" onClick={onStop}>
            <Square className="h-6 w-6" aria-hidden="true" />
            {t('voice.mic.stop')}
          </Button>
          <Button variant="ghost" className="w-full" onClick={onCancel}>
            {t('voice.mic.cancel')}
          </Button>
        </div>
      ) : (
        <div>
          <Button size="xl-farmer" disabled={busy} onClick={onMic}>
            <Mic className="h-6 w-6" aria-hidden="true" />
            {t('voice.mic.start')}
          </Button>
          <p className="mt-1 text-center text-sm text-muted">
            {t('voice.mic.limit', { seconds: formatNumber(maxSeconds, locale) })}
          </p>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2">
        {photo ? (
          <>
            <p className="text-sm">{t('voice.photo.added')}</p>
            <Button variant="ghost" size="sm" onClick={() => onPhoto(undefined)}>
              <X className="h-4 w-4" aria-hidden="true" />
              {t('voice.photo.remove')}
            </Button>
          </>
        ) : (
          <label
            htmlFor={photoId}
            className="inline-flex min-h-11 cursor-pointer items-center gap-2 rounded-md border border-border px-3 font-medium"
          >
            <ImagePlus className="h-5 w-5" aria-hidden="true" />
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
      </div>

      <form
        className="space-y-2"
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
        <Button type="submit" variant="outline" disabled={busy || !text.trim()}>
          <Send className="h-5 w-5" aria-hidden="true" />
          {t('voice.text.send')}
        </Button>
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
    <div className="space-y-3">
      <div className="ms-8 rounded-xl bg-primary-soft p-3">
        {said ? (
          <>
            <p className="text-sm text-muted">{label}</p>
            <p className="text-lg" lang="bn">
              {said}
            </p>
            {turn.input_kind === 'audio' ? (
              <p className="mt-1 text-sm text-muted">{t('voice.turn.heardWrong')}</p>
            ) : null}
          </>
        ) : (
          <p className="text-sm text-muted">{t('voice.turn.photo')}</p>
        )}
      </div>
      {turn.status === 'failed' ? (
        <div className="space-y-3">
          <Card>
            <p>
              {t(`voice.error.${turn.error_code ?? 'failed'}`, {
                defaultValue: t('voice.error.failed'),
              })}
            </p>
          </Card>
          {turn.error_code === 'llm_unavailable' || turn.error_code === 'cap_reached' ? (
            <OfficerHelpCard
              region={conversation?.region_code ?? savedRegion()}
              conversation={conversation}
            />
          ) : null}
        </div>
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
          <Card className="border-success">
            <div className="flex items-center gap-3">
              <Leaf className="h-8 w-8 text-success" aria-hidden="true" />
              <p className="text-lg font-semibold">{t('voice.advice.healthy')}</p>
            </div>
            <p className="mt-2 text-sm text-muted">{t('cg.result.aiNote')}</p>
          </Card>
        )
      }
      const name = (locale === 'bn' ? reply.disease_bn : reply.disease_en) ?? reply.disease ?? ''
      const intro = t(`voice.advice.${reply.basis ?? 'words'}`, { name })
      const advice = reply.advice
      return (
        <div className="space-y-3">
          <Card className="border-primary">
            <p className="text-xl font-semibold text-primary">{intro}</p>
            {reply.basis === 'words' ? (
              <p className="mt-1 text-muted">{t('voice.advice.wordsHint')}</p>
            ) : null}
            <p className="mt-2 text-sm text-muted">
              {t(reply.basis === 'photo' ? 'cg.result.aiNote' : 'voice.advice.aiNoteWords')}
            </p>
          </Card>
          {advice ? (
            <AdviceCard
              advice={advice}
              source={reply.advice_source ?? 'none'}
              readText={[intro, advice.summary_bn, ...advice.steps_bn, advice.safety_bn].join('। ')}
            />
          ) : (
            <Card>
              <p>{t('cg.result.noAdvice')}</p>
            </Card>
          )}
          <CitationsCard citations={turn.citations} />
        </div>
      )
    }
    case 'not_sure': {
      const body = t(`voice.notSure.${reply.reason}`, {
        defaultValue: t('voice.notSure.need_more_info'),
      })
      return (
        <Card className="border-sky">
          <div className="flex items-start gap-3">
            <CircleHelp className="h-8 w-8 shrink-0 text-sky" aria-hidden="true" />
            <div>
              <p className="text-lg font-semibold">{t('notSure.title')}</p>
              <p className="mt-1">{body}</p>
            </div>
          </div>
          <div className="mt-3 flex flex-wrap gap-2">
            <ListenButton text={body} />
            <Button asChild variant="outline" size="sm">
              <Link to="/app/scan">{t('cg.scan.camera')}</Link>
            </Button>
          </div>
        </Card>
      )
    }
    case 'escalate': {
      const body = reply.message ? pick(reply.message, locale) : t('voice.escalate.human_requested')
      const urgent = reply.reason === 'risk_words'
      return (
        <div className="space-y-3">
          <Card className={urgent ? 'border-danger' : 'border-warning'}>
            <div className="flex items-start gap-3">
              {urgent ? (
                <ShieldAlert className="h-8 w-8 shrink-0 text-danger" aria-hidden="true" />
              ) : (
                <UserRound className="h-8 w-8 shrink-0 text-warning" aria-hidden="true" />
              )}
              <div>
                <p className="text-lg font-semibold">{t('voice.escalate.title')}</p>
                <p className="mt-1 text-lg">{body}</p>
              </div>
            </div>
            <div className="mt-3">
              <ListenButton text={body} />
            </div>
          </Card>
          <OfficerHelpCard region={region} conversation={conversation} />
        </div>
      )
    }
    case 'out_of_scope':
      return (
        <Card className="border-sky">
          <p className="text-lg">
            {reply.message ? pick(reply.message, locale) : t('voice.outOfScope.not_rice')}
          </p>
        </Card>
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
    <Card>
      <div className="flex items-start gap-3">
        <Phone className="mt-1 h-6 w-6 shrink-0 text-primary" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <CardTitle>{t('voice.help.title')}</CardTitle>
          {help.data?.callCentre ? (
            <div className="mt-2 grid gap-2">
              <Button asChild size="lg">
                <a href={`tel:${help.data.callCentre.number}`}>
                  <Phone className="h-5 w-5" aria-hidden="true" />
                  {t('voice.help.call', { name: t('voice.help.callCentre') })}
                </a>
              </Button>
              <p className="text-sm text-muted">{pick(help.data.callCentre.hours, locale)}</p>
            </div>
          ) : (
            <p className="mt-1 text-sm text-muted">{t('voice.help.noNumber')}</p>
          )}
          <p className="mt-2">
            {help.data ? pick(help.data.guidance, locale) : t('cg.office.body')}
          </p>
          <Button className="mt-3" variant="outline" onClick={() => setPreview(true)}>
            <Share2 className="h-5 w-5" aria-hidden="true" />
            {t('voice.help.share')}
          </Button>
          {copied ? (
            <p className="mt-2 text-sm" role="status">
              {t('voice.help.copied')}
            </p>
          ) : null}
        </div>
      </div>
      <Sheet
        open={preview}
        onOpenChange={setPreview}
        title={t('voice.help.previewTitle')}
        description={t('voice.help.previewNote')}
      >
        <pre className="whitespace-pre-wrap rounded-md bg-surface-2 p-3 font-sans" lang="bn">
          {summary}
        </pre>
        <Button className="mt-3" size="xl-farmer" onClick={() => void share()}>
          <Share2 className="h-5 w-5" aria-hidden="true" />
          {t('voice.help.confirmShare')}
        </Button>
      </Sheet>
    </Card>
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
  if (notice.kind === 'queued') return <p>{t('voice.turn.queuedOffline')}</p>
  if (notice.kind === 'queueFull') return <p>{t('voice.turn.queueFull')}</p>
  if (notice.kind === 'mic') {
    return (
      <Card className="border-warning">
        <p className="font-medium">{t(`voice.mic.${notice.code}`)}</p>
        {notice.code === 'denied' ? (
          <p className="mt-1 text-sm text-muted">{t('voice.mic.deniedHint')}</p>
        ) : null}
      </Card>
    )
  }
  return (
    <Card className="border-warning">
      <p className="font-medium">
        {t(`voice.error.${notice.code}`, { defaultValue: t('voice.error.generic') })}
      </p>
      {notice.requestId ? (
        <p className="mt-1 font-mono text-xs text-muted">{notice.requestId}</p>
      ) : null}
    </Card>
  )
}

export default VoicePage
