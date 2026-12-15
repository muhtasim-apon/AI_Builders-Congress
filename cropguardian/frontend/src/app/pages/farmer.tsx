import { useQueryClient } from '@tanstack/react-query'
import {
  BookOpen,
  Camera,
  ChevronRight,
  CircleCheck,
  CircleHelp,
  Clock,
  Image as ImageIcon,
  KeyRound,
  Leaf,
  LogOut,
  Megaphone,
  Mic,
  ShieldCheck,
  ThumbsDown,
  ThumbsUp,
} from 'lucide-react'
import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { BottomTabBar } from '../../components/nav/BottomTabBar'
import { OfflineBanner } from '../../components/nav/OfflineBanner'
import { Badge } from '../../components/ui/badge'
import { Button } from '../../components/ui/button'
import { Card } from '../../components/ui/card'
import { ConfidenceBandChip } from '../../components/ui/chips'
import { Ring } from '../../components/ui/progress'
import {
  AtmosphericGradient,
  BotanicalGrowth,
  CropScanAnimation,
  LivingFieldContours,
} from '../../components/app/LivingEarth'
import { useUiPrefs, TEXT_SCALES } from '../../lib/uiPrefs'
import { AnimatedOutlet } from '../../components/app/PageTransition'
import { NativeSelect } from '../../components/ui/controls'
import { EmptyState, ErrorState, SkeletonCard } from '../../components/ui/states'
import {
  DIVISIONS,
  compressPhoto,
  newIdempotencyKey,
  scanKeys,
  uploadScan,
  useAlerts,
  useKbSources,
  useMarkNotificationsRead,
  useNotifications,
  useScan,
  useScanFeedback,
  useScans,
  type OutbreakAlert,
  type Scan,
} from '../../features/scans/api'
import { ApiError } from '../../lib/api'
import { dayPart, formatDate, formatExact, formatNumber } from '../../lib/format'
import { flushOutbox, outbox } from '../../lib/outbox'
import { REGION_KEY, savedRegion } from '../../features/scans/region'
import {
  AdviceCard,
  CitationsCard,
  ListenButton,
  OfficeCard,
} from '../../features/scans/AdviceViews'
import { useOnline } from '../../lib/useOnline'
import { isLocale } from '../../i18n'
import { useAuth } from '../auth'
import { AlertSettings } from '../../features/push/AlertSettings'
import { rememberScanPhoto, scanPhoto } from '../../features/scans/preview'
import { FormError, LanguageToggle } from '../ui'

function useLocale() {
  const { i18n } = useTranslation()
  return isLocale(i18n.language) ? i18n.language : 'bn'
}

function isNetworkError(err: unknown): boolean {
  return err instanceof ApiError && err.status === 0
}

/** Sends queued photos when the phone is back online; same Idempotency-Key => never a duplicate. */
function OutboxSync({ onCount }: { onCount: (n: number) => void }) {
  const online = useOnline()
  const client = useQueryClient()
  useEffect(() => {
    let cancelled = false
    const run = async () => {
      if (online) {
        const sent = await flushOutbox(
          (item) => uploadScan(item.blob, item.region, item.key),
          isNetworkError,
        )
        if (sent > 0) await client.invalidateQueries({ queryKey: scanKeys.all })
      }
      const left = (await outbox.list()).length
      if (!cancelled) onCount(left)
    }
    void run()
    return () => {
      cancelled = true
    }
  }, [online, client, onCount])
  return null
}

export function FarmerLayout() {
  const [queued, setQueued] = useState(0)
  const { t } = useTranslation()
  return (
    <div>
      <OfflineBanner />
      <OutboxSync onCount={setQueued} />
      {queued > 0 ? (
        <p
          role="status"
          className="mt-3 rounded-md border border-warning bg-warning-bg p-3 text-warning"
        >
          {t('cg.history.queued', { count: queued })}
        </p>
      ) : null}
      <AnimatedOutlet depth="page" stagger />
      <BottomTabBar />
    </div>
  )
}

// ------------------------------------------------------------------------------------- home
/** Okabe-Ito disease palette; always paired with the disease name (never colour alone). */
const DISEASE_TONES = [
  'bg-disease-1',
  'bg-disease-2',
  'bg-disease-3',
  'bg-disease-4',
  'bg-disease-5',
  'bg-disease-6',
  'bg-disease-7',
]

export function FarmerHomePage() {
  const { t } = useTranslation()
  const locale = useLocale()
  const { state } = useAuth()
  const scans = useScans()
  const alerts = useAlerts()
  const kb = useKbSources()
  const all = scans.data ?? []
  // "Confident" = the model gave an answer instead of abstaining; it is not a correctness claim.
  const confident = all.filter((s) => s.status !== 'not_sure').length
  const diseases = Object.entries(kb.data?.diseases ?? {})
  const n = (x: number) => formatNumber(x, locale)
  return (
    <section>
      <header className="earth-page-heading">
        <p>{formatDate(new Date(), locale)}</p>
        <h1>
          {t(`farmerHome.greeting.${dayPart(new Date())}`, { name: state?.display_name ?? '' })}
        </h1>
        <p>{t('earth.farmerIntro')}</p>
      </header>
      <AtmosphericGradient className="earth-scan-panel">
        <LivingFieldContours />
        <BotanicalGrowth />
        <h2>{t('earth.scanTitle')}</h2>
        <p>{t('earth.scanBody')}</p>
        <Link to="/app/scan" className="earth-gold-button">
          <Camera aria-hidden="true" />
          {t('earth.scanCta')}
        </Link>
      </AtmosphericGradient>
      <Button asChild size="xl-farmer" variant="outline">
        <Link to="/app/ask">
          <Mic className="h-6 w-6" aria-hidden="true" />
          {t('voice.entry')}
        </Link>
      </Button>
      <nav className="earth-quick-links" aria-label={t('navShell.main')}>
        <Link to="/app/history">
          <Clock aria-hidden="true" />
          {t('nav.history')}
        </Link>
        <Link to="/app/alerts">
          <Megaphone aria-hidden="true" />
          {t('nav.alerts')}
        </Link>
        <Link to="/trust">
          <BookOpen aria-hidden="true" />
          {t('earth.guidance')}
        </Link>
      </nav>
      {scans.data ? (
        <div className="earth-metrics">
          {[
            [all.length, 'cg.ui2.statScans'],
            [all.filter((s) => s.status === 'diagnosed').length, 'cg.ui2.statDiagnosed'],
            [all.filter((s) => s.status === 'not_sure').length, 'cg.stats.notSure'],
          ].map(([n, key]) => (
            <div className="earth-metric" key={key}>
              <strong>{formatNumber(Number(n), locale)}</strong>
              <span>{t(String(key))}</span>
            </div>
          ))}
        </div>
      ) : null}
      {scans.data ? (
        <Card className="earth-confidence flex items-center gap-4">
          <Ring
            value={all.length ? confident / all.length : 0}
            label={t('cg.ui2.ringTitle')}
            size={84}
          >
            <span className="font-numeric text-lg font-semibold tabular-nums">
              {all.length ? `${n(confident)}/${n(all.length)}` : n(0)}
            </span>
          </Ring>
          <div>
            <p className="text-lg font-semibold">{t('cg.ui2.ringTitle')}</p>
            <p className="text-sm text-muted">
              {all.length ? t('cg.ui2.ringBody') : t('cg.ui2.ringEmpty')}
            </p>
          </div>
        </Card>
      ) : null}
      {diseases.length ? (
        <div className="earth-diseases">
          <div className="flex items-center justify-between gap-3">
            <h2>{t('cg.ui2.diseasesTitle')}</h2>
            <Link
              to="/trust"
              className="min-h-[48px] content-center text-sm text-primary underline"
            >
              {t('cg.ui2.viewAll')}
            </Link>
          </div>
          <ul>
            {diseases.map(([code, names], idx) => (
              <li key={code}>
                <span className={DISEASE_TONES[idx % DISEASE_TONES.length]} aria-hidden="true" />
                <div>
                  <Leaf aria-hidden="true" />
                  <p className="font-semibold" lang={locale}>
                    {locale === 'bn' ? names.bn : names.en}
                  </p>
                  <p className="text-xs text-muted">{t('cg.ui2.diseaseHint')}</p>
                </div>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      <div className="earth-columns">
        <div>
          <h2>{t('farmerHome.recent.title')}</h2>
          {scans.isPending ? <SkeletonCard /> : null}
          <FormError error={scans.error} />
          {scans.data?.length === 0 ? (
            <EmptyState
              icon={ImageIcon}
              title={t('farmerHome.recent.empty')}
              description={t('farmerHome.recent.hint')}
            />
          ) : null}
          <ul className="space-y-3">
            {scans.data?.slice(0, 5).map((scan) => (
              <ScanRow key={scan.id} scan={scan} />
            ))}
          </ul>
        </div>
        <div>
          <h2>{t('farmerHome.alerts.title')}</h2>
          {alerts.isPending ? <SkeletonCard /> : null}
          <FormError error={alerts.error} />
          {alerts.data?.length === 0 ? (
            <Card>
              <ShieldCheck className="mb-3 h-7 w-7 text-primary" aria-hidden="true" />
              <p>{t('farmerHome.alerts.empty')}</p>
              <p className="mt-2 text-sm text-muted">{t('cg.alerts.emptyHint')}</p>
            </Card>
          ) : null}
          <div className="space-y-3">
            {alerts.data?.slice(0, 2).map((a) => (
              <AlertCard key={a.id} alert={a} />
            ))}
          </div>
        </div>
      </div>
    </section>
  )
}

function ScanRow({ scan }: { scan: Scan }) {
  const { t } = useTranslation()
  const locale = useLocale()
  const name =
    scan.status === 'diagnosed'
      ? locale === 'bn'
        ? scan.disease_bn
        : scan.disease_en
      : scan.status === 'healthy'
        ? t('cg.history.healthy')
        : t('cg.history.notSure')
  const Icon =
    scan.status === 'diagnosed' ? Leaf : scan.status === 'healthy' ? CircleCheck : CircleHelp
  return (
    <li>
      <Link
        to={`/app/scan/${scan.id}`}
        className="flex min-h-[56px] items-center gap-3 rounded-lg border border-border cg-glass p-3 hover:border-primary"
      >
        <Icon className="h-6 w-6 shrink-0 text-primary" aria-hidden="true" />
        <span className="flex-1">
          <span className="block font-semibold">{name}</span>
          <span className="block text-sm text-muted">{formatExact(scan.created_at, locale)}</span>
        </span>
        <ChevronRight className="h-5 w-5 text-muted" aria-hidden="true" />
        <span className="sr-only">{t('cg.history.open')}</span>
      </Link>
    </li>
  )
}

// ------------------------------------------------------------------------------------- scan
export function ScanPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const client = useQueryClient()
  const online = useOnline()
  const cameraRef = useRef<HTMLInputElement>(null)
  const galleryRef = useRef<HTMLInputElement>(null)
  const selectId = useId()
  const [region, setRegion] = useState(savedRegion)
  const [photo, setPhoto] = useState<Blob | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [note, setNote] = useState<string | null>(null)

  const preview = useMemo(() => (photo ? URL.createObjectURL(photo) : null), [photo])
  useEffect(() => () => (preview ? URL.revokeObjectURL(preview) : undefined), [preview])

  const choose = async (file: File | undefined) => {
    setError(null)
    setNote(null)
    if (!file) return
    setPhoto(await compressPhoto(file))
  }

  const send = async () => {
    if (!photo) return
    try {
      window.localStorage.setItem(REGION_KEY, region) // forbidden-ok: coarse UI preference
    } catch {
      // preference only
    }
    const key = newIdempotencyKey()
    if (!online) {
      const ok = await outbox.add({ key, region, blob: photo, createdAt: Date.now() })
      setNote(ok ? t('cg.scan.queued') : t('cg.scan.queueFull'))
      if (ok) setPhoto(null)
      return
    }
    setBusy(true)
    setError(null)
    try {
      const scan = await uploadScan(photo, region, key)
      rememberScanPhoto(scan.id, photo)
      client.setQueryData(scanKeys.one(scan.id), scan)
      await client.invalidateQueries({ queryKey: scanKeys.all })
      navigate(`/app/scan/${scan.id}`)
    } catch (err) {
      if (isNetworkError(err)) {
        const queued = await outbox.add({ key, region, blob: photo, createdAt: Date.now() })
        setNote(t(queued ? 'cg.scan.queued' : 'cg.scan.queueFull'))
        if (queued) setPhoto(null)
      } else {
        setError(err)
      }
    } finally {
      setBusy(false)
    }
  }

  const options = DIVISIONS.map((code) => ({
    value: code,
    label: t(`cg.division.${code}`, { defaultValue: code }),
  }))

  return (
    <section>
      <header className="earth-page-heading">
        <h1>{t('scan.title')}</h1>
        <p>{t('cg.scan.intro')}</p>
      </header>
      <div className="earth-scanner">
        <div className="earth-capture">
          {preview && photo ? (
            <img src={preview} alt={t('cg.scan.preview')} />
          ) : (
            <CropScanAnimation active={busy} />
          )}
          {busy && preview ? (
            <div className="earth-pending">
              <CropScanAnimation active />
            </div>
          ) : null}
          <p role={busy ? 'status' : undefined} aria-live="polite">
            {t(busy ? 'cg.scan.working' : 'scan.hint.oneLeaf')}
          </p>
        </div>
        <div className="earth-capture-controls">
          <label htmlFor={selectId} className="block font-medium">
            {t('cg.region.label')}
          </label>
          <NativeSelect
            id={selectId}
            value={region}
            options={options}
            disabled={busy}
            onChange={(e) => setRegion(e.target.value)}
            aria-describedby={`${selectId}-hint`}
          />
          <p id={`${selectId}-hint`} className="text-sm text-muted">
            {t('cg.region.hint')}
          </p>
          <input
            ref={cameraRef}
            type="file"
            accept="image/*"
            capture="environment"
            className="sr-only"
            tabIndex={-1}
            aria-hidden="true"
            onChange={(e) => void choose(e.target.files?.[0])}
          />
          <input
            ref={galleryRef}
            type="file"
            accept="image/jpeg,image/png,image/webp"
            className="sr-only"
            tabIndex={-1}
            aria-hidden="true"
            onChange={(e) => void choose(e.target.files?.[0])}
          />
          {photo ? (
            <>
              <Button size="xl-farmer" loading={busy} onClick={() => void send()}>
                <ShieldCheck aria-hidden="true" />
                {t('cg.scan.send')}
              </Button>
              <Button
                variant="outline"
                className="w-full"
                disabled={busy}
                onClick={() => setPhoto(null)}
              >
                {t('cg.scan.change')}
              </Button>
            </>
          ) : (
            <>
              <Button size="xl-farmer" onClick={() => cameraRef.current?.click()}>
                <Camera aria-hidden="true" />
                {t('cg.scan.camera')}
              </Button>
              <Button
                size="xl-farmer"
                variant="outline"
                onClick={() => galleryRef.current?.click()}
              >
                <ImageIcon aria-hidden="true" />
                {t('cg.scan.gallery')}
              </Button>
            </>
          )}
          <ul className="space-y-2 border-t border-border pt-4 text-sm text-muted">
            <li>{t('scan.hint.oneLeaf')}</li>
            <li>{t('notSure.tipLight')}</li>
            <li>{t('cg.scan.riceOnly')}</li>
          </ul>
          {note ? (
            <p
              role="status"
              className="rounded-md border border-warning bg-warning-bg p-3 text-warning"
            >
              {note}
            </p>
          ) : null}
          <FormError error={error} />
          <p className="text-sm text-muted">{t('cg.scan.privacy')}</p>
        </div>
      </div>
    </section>
  )
}

// ------------------------------------------------------------------------------------- result
export function ResultPage() {
  const { id = '' } = useParams()
  const { t } = useTranslation()
  const locale = useLocale()
  const scan = useScan(id)
  const photo = scanPhoto(id)
  const preview = useMemo(() => (photo ? URL.createObjectURL(photo) : null), [photo])
  useEffect(
    () => () => {
      if (preview) URL.revokeObjectURL(preview)
    },
    [preview],
  )

  if (scan.isPending) return <SkeletonCard />
  if (scan.isError) {
    const err = scan.error
    return (
      <ErrorState
        title={t('errors.notFound')}
        requestId={err instanceof ApiError ? err.requestId : undefined}
        onRetry={() => void scan.refetch()}
      />
    )
  }
  const s = scan.data
  return (
    <section className="earth-result space-y-5">
      <h1>{t('result.title')}</h1>
      <p className="text-sm text-muted">{formatExact(s.created_at, locale)}</p>

      {preview ? (
        <img
          src={preview}
          alt={t('cg.scan.preview')}
          className="max-h-96 w-full rounded-xl bg-surface-2 object-contain"
        />
      ) : (
        <p className="rounded-lg border border-border bg-surface p-4 text-sm text-muted">
          {t('earth.noPhoto')}
        </p>
      )}
      {s.status === 'diagnosed' ? <Diagnosed scan={s} /> : null}
      {s.status === 'healthy' ? (
        <>
          <Card className="border-success">
            <div className="flex items-center gap-3">
              <CircleCheck className="h-10 w-10 text-success" aria-hidden="true" />
              <div>
                <p className="text-xl font-semibold">{t('result.healthy')}</p>
                {s.confidence_band ? <ConfidenceBandChip band={s.confidence_band} /> : null}
              </div>
            </div>
            <p className="mt-3">{t('cg.result.healthyBody')}</p>
            <p className="mt-2 text-sm text-muted">{t('cg.result.aiNote')}</p>
          </Card>
          {s.advice ? (
            <>
              <AdviceCard
                advice={s.advice}
                source={s.advice_source}
                readText={[s.advice.summary_bn, ...s.advice.steps_bn, s.advice.safety_bn].join(
                  '। ',
                )}
              />
              <CitationsCard citations={s.citations} />
            </>
          ) : null}
        </>
      ) : null}
      {s.status === 'not_sure' ? <NotSure scan={s} /> : null}
      {s.advice && s.advice_source !== 'none' ? <AdviceFeedback scan={s} /> : null}

      <Button asChild size="xl-farmer" variant="secondary">
        <Link to={`/app/ask?scan=${encodeURIComponent(s.id)}`}>
          <Mic className="h-6 w-6" aria-hidden="true" />
          {t('voice.askAboutScan')}
        </Link>
      </Button>
      <Button asChild size="xl-farmer" variant="outline">
        <Link to="/app/scan">
          <Camera className="h-6 w-6" aria-hidden="true" />
          {t('cg.result.scanAgain')}
        </Link>
      </Button>

      <details className="rounded-md border border-border p-3 text-sm text-muted">
        <summary className="cursor-pointer">{t('cg.result.technical')}</summary>
        <p className="mt-2">
          {t('cg.result.technicalBody', {
            model: s.model ?? '-',
            prompt: s.prompt_version ?? '-',
            kb: s.kb_version,
          })}
        </p>
      </details>
    </section>
  )
}

function AdviceFeedback({ scan }: { scan: Scan }) {
  const { t } = useTranslation()
  const save = useScanFeedback(scan.id)
  if (scan.my_feedback != null) {
    return (
      <p role="status" className="rounded-lg border border-border bg-surface p-4">
        {t('result.feedback.thanks')}
      </p>
    )
  }
  return (
    <Card>
      <p className="text-lg font-semibold">{t('result.feedback.question')}</p>
      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        <Button
          size="xl-farmer"
          variant="outline"
          disabled={save.isPending}
          onClick={() => save.mutate(true)}
        >
          <ThumbsUp className="h-6 w-6" aria-hidden="true" />
          {t('result.feedback.helpful')}
        </Button>
        <Button
          size="xl-farmer"
          variant="outline"
          disabled={save.isPending}
          onClick={() => save.mutate(false)}
        >
          <ThumbsDown className="h-6 w-6" aria-hidden="true" />
          {t('result.feedback.notHelpful')}
        </Button>
      </div>
      {save.isError ? (
        <p role="alert" className="mt-3 text-sm text-danger">
          {t('errors.generic')}
        </p>
      ) : null}
    </Card>
  )
}

function Diagnosed({ scan }: { scan: Scan }) {
  const { t } = useTranslation()
  const locale = useLocale()
  const name = locale === 'bn' ? scan.disease_bn : scan.disease_en
  const advice = scan.advice
  const readText = advice
    ? [name, advice.summary_bn, ...advice.steps_bn, advice.safety_bn].join('। ')
    : (name ?? '')
  return (
    <>
      <Card className="border-primary">
        <p className="text-sm font-medium text-muted">{t('cg.result.diagnosed')}</p>
        <p className="mt-1 text-2xl font-semibold text-primary">{name}</p>
        <div className="mt-2 flex flex-wrap items-center gap-2">
          {scan.confidence_band ? <ConfidenceBandChip band={scan.confidence_band} /> : null}
        </div>
        <p className="mt-3 text-sm text-muted">{t('cg.result.aiNote')}</p>
      </Card>

      {advice ? (
        <AdviceCard advice={advice} source={scan.advice_source} readText={readText} />
      ) : (
        <Card>
          <p>{t('cg.result.noAdvice')}</p>
        </Card>
      )}
      <CitationsCard citations={scan.citations} />
      <OfficeCard />
    </>
  )
}

function NotSure({ scan }: { scan: Scan }) {
  const { t } = useTranslation()
  const reason = scan.reason ?? 'low_confidence'
  const body = t(`cg.reason.${reason}`)
  return (
    <>
      <Card className="border-sky">
        <div className="flex items-start gap-3">
          <CircleHelp className="h-10 w-10 shrink-0 text-sky" aria-hidden="true" />
          <div>
            <p className="text-xl font-semibold">{t('notSure.title')}</p>
            <p className="mt-1">{body}</p>
            <p className="mt-2 text-muted">{t('notSure.body')}</p>
          </div>
        </div>
        <ul className="mt-3 list-disc space-y-1 ps-6">
          <li>{t('notSure.tipLight')}</li>
          <li>{t('notSure.tipClose')}</li>
          <li>{t('scan.hint.blurry')}</li>
        </ul>
        <div className="mt-3">
          <ListenButton text={[t('notSure.title'), body, t('notSure.tipLight')].join('। ')} />
        </div>
      </Card>
      <OfficeCard />
    </>
  )
}

// ------------------------------------------------------------------------------------- history
export function HistoryPage() {
  const { t } = useTranslation()
  const scans = useScans()
  return (
    <section>
      <h1>{t('history.title')}</h1>
      {scans.isPending ? <SkeletonCard className="mt-4" /> : null}
      {scans.isError ? <FormError error={scans.error} /> : null}
      {scans.data && scans.data.length === 0 ? (
        <EmptyState icon={Clock} title={t('history.empty')} description={t('history.hint')} />
      ) : null}
      <ul className="mt-4 space-y-2">
        {scans.data?.map((s) => (
          <ScanRow key={s.id} scan={s} />
        ))}
      </ul>
    </section>
  )
}

// ------------------------------------------------------------------------------------- alerts
export function AlertCard({ alert, children }: { alert: OutbreakAlert; children?: ReactNode }) {
  const { t } = useTranslation()
  const locale = useLocale()
  const disease = (locale === 'bn' ? alert.disease_bn : alert.disease_en) ?? alert.disease
  const region = locale === 'bn' ? alert.region_bn : alert.region_en
  const days = Math.max(
    1,
    Math.ceil((Date.parse(alert.window_end) - Date.parse(alert.window_start)) / 86_400_000),
  )
  return (
    <Card className="border-warning">
      <div className="flex items-start gap-3">
        <Megaphone className="mt-1 h-6 w-6 shrink-0 text-warning" aria-hidden="true" />
        <div className="flex-1">
          <Badge tone="warning">{t('cg.alerts.unverified')}</Badge>
          <p className="mt-2 text-lg font-semibold">{disease}</p>
          <p className="mt-1">
            {t('cg.alerts.body', {
              region,
              count: formatNumber(alert.case_count, locale),
              days: formatNumber(days, locale),
              disease,
            })}
          </p>
          {alert.risk_band && alert.risk_band !== 'unknown' ? (
            <p className="mt-1 text-sm">
              {t('cg.alerts.riskBand', { band: t(`cg.alerts.band.${alert.risk_band}`) })}
            </p>
          ) : null}
          {alert.status === 'approved' ? (
            <p className="mt-2 text-sm text-muted">{t('cg.alerts.approvedNote')}</p>
          ) : null}
          {children}
        </div>
      </div>
    </Card>
  )
}

/** Unread in-app notifications (approved alerts for the farmer's division; D-055). */
function NewAlertsNotice() {
  const { t } = useTranslation()
  const locale = useLocale()
  const notes = useNotifications()
  const markRead = useMarkNotificationsRead()
  const unread = notes.data?.notifications.filter((n) => !n.read) ?? []
  if (unread.length === 0) return null
  return (
    <Card className="mt-4 border-warning" role="status">
      <p className="font-semibold">
        {t('cg.alerts.newForYou', { count: unread.length, n: formatNumber(unread.length, locale) })}
      </p>
      <Button
        className="mt-3"
        variant="secondary"
        disabled={markRead.isPending}
        onClick={() => markRead.mutate(unread.map((n) => n.id))}
      >
        {t('cg.alerts.markRead')}
      </Button>
    </Card>
  )
}

export function AlertsPage() {
  const { t } = useTranslation()
  const alerts = useAlerts()
  return (
    <section>
      <h1>{t('cg.alerts.title')}</h1>
      <NewAlertsNotice />
      <AlertSettings />
      {alerts.isPending ? <SkeletonCard className="mt-4" /> : null}
      {alerts.isError ? <FormError error={alerts.error} /> : null}
      {alerts.data && alerts.data.length === 0 ? (
        <EmptyState
          icon={Megaphone}
          title={t('cg.alerts.empty')}
          description={t('cg.alerts.emptyHint')}
        />
      ) : null}
      <div className="mt-4 space-y-3">
        {alerts.data?.map((a) => (
          <AlertCard key={a.id} alert={a} />
        ))}
      </div>
    </section>
  )
}

// ------------------------------------------------------------------------------------- more
export function MorePage() {
  const { t } = useTranslation()
  const { signOut } = useAuth()
  const [prefs, setPrefs] = useUiPrefs()
  const linkClass =
    'flex min-h-[56px] items-center gap-3 rounded-lg border border-border cg-glass p-3 hover:border-primary'
  return (
    <section className="earth-settings space-y-4">
      <h1>{t('cg.more.title')}</h1>
      <div className="flex items-center justify-between gap-2 rounded-lg border border-border cg-glass p-3">
        <span>{t('cg.more.language')}</span>
        <LanguageToggle />
      </div>
      <Link to="/trust" className={linkClass}>
        <ShieldCheck className="h-6 w-6 text-primary" aria-hidden="true" />
        <span className="flex-1">{t('cg.more.trust')}</span>
        <ChevronRight className="h-5 w-5 text-muted" aria-hidden="true" />
      </Link>
      <Link to="/account/sessions" className={linkClass}>
        <KeyRound className="h-6 w-6 text-primary" aria-hidden="true" />
        <span className="flex-1">{t('cg.more.sessions')}</span>
        <ChevronRight className="h-5 w-5 text-muted" aria-hidden="true" />
      </Link>
      <div className="earth-settings-group">
        <h2 className="text-card">{t('earth.accessibility')}</h2>
        <div className="earth-settings-row">
          <label htmlFor="text-size">{t('earth.textSize')}</label>
          <select
            id="text-size"
            className="rounded-md border border-border bg-surface px-3"
            value={prefs.textScale}
            onChange={(e) =>
              setPrefs({ textScale: TEXT_SCALES.find((x) => x === Number(e.target.value)) ?? 100 })
            }
          >
            {TEXT_SCALES.map((size) => (
              <option key={size} value={size}>
                {t(`earth.text${size}`)}
              </option>
            ))}
          </select>
        </div>
      </div>
      <Button variant="outline" className="w-full" onClick={() => void signOut()}>
        <LogOut className="h-5 w-5" aria-hidden="true" />
        {t('cg.more.logout')}
      </Button>
    </section>
  )
}
