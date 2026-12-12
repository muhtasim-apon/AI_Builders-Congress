import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { KeyRound, BookOpen, ShieldCheck } from 'lucide-react'
import { useAlerts, useScanStats } from '../../features/scans/api'
import { formatNumber } from '../../lib/format'
import { isLocale } from '../../i18n'
import { FormError } from '../ui'
import { SkeletonCard } from '../../components/ui/states'
import { ScanStatsChart } from './ScanStatsChart'
import { AtmosphericGradient, LivingFieldContours } from '../../components/app/LivingEarth'
import { AlertCard } from './farmer'

/** Administrative overview uses the existing staff-only, tenant-scoped endpoints. */
export default function AdminHome() {
  const { t, i18n } = useTranslation()
  const locale = isLocale(i18n.language) ? i18n.language : 'bn'
  const stats = useScanStats()
  const alerts = useAlerts()
  const rows = stats.data?.divisions ?? []
  const totals = rows.reduce(
    (a, r) => ({
      total: a.total + r.diagnosed + r.not_sure + r.healthy,
      unsure: a.unsure + r.not_sure,
      diagnosed: a.diagnosed + r.diagnosed,
    }),
    { total: 0, unsure: 0, diagnosed: 0 },
  )
  return (
    <section>
      <AtmosphericGradient className="earth-staff-cover">
        <LivingFieldContours />
        <div className="relative">
          <h1>{t('home.admin')}</h1>
          <p>{t('earth.adminIntro')}</p>
        </div>
      </AtmosphericGradient>
      {stats.isPending ? <SkeletonCard /> : null}
      <FormError error={stats.error} />
      {stats.data ? (
        <>
          <h2 className="text-card">{t('earth.staffWindow')}</h2>
          <div className="earth-metrics">
            {[
              [totals.total, 'cg.ui2.statScans'],
              [totals.diagnosed, 'cg.stats.diagnosed'],
              [totals.unsure, 'cg.stats.notSure'],
            ].map(([n, label]) => (
              <div className="earth-metric" key={label}>
                <strong>{formatNumber(Number(n), locale)}</strong>
                <span>{t(String(label))}</span>
              </div>
            ))}
          </div>
          <p className="mb-6 text-sm text-muted">{t('earth.staffLimits')}</p>
        </>
      ) : null}
      <ScanStatsChart />
      <div className="earth-columns">
        <div>
          <h2>{t('earth.approved')}</h2>
          <FormError error={alerts.error} />
          {alerts.isPending ? <SkeletonCard /> : null}
          <div className="space-y-4">
            {alerts.data
              ?.filter((a) => a.status === 'approved')
              .map((a) => (
                <AlertCard key={a.id} alert={a} />
              ))}
            {alerts.data && !alerts.data.some((a) => a.status === 'approved') ? (
              <p className="text-muted">{t('cg.alerts.empty')}</p>
            ) : null}
          </div>
        </div>
        <div>
          <h2>{t('earth.account')}</h2>
          <nav className="space-y-3">
            <Link
              className="flex min-h-[56px] items-center gap-3 rounded-lg border border-border bg-surface p-4"
              to="/account/sessions"
            >
              <KeyRound aria-hidden="true" />
              {t('auth.sessions.title')}
            </Link>
            <Link
              className="flex min-h-[56px] items-center gap-3 rounded-lg border border-border bg-surface p-4"
              to="/trust"
            >
              <BookOpen aria-hidden="true" />
              {t('cg.more.trust')}
            </Link>
          </nav>
          <p className="mt-5 flex items-start gap-3 text-sm text-muted">
            <ShieldCheck aria-hidden="true" />
            {t('cg.trust.notMeasured')}
          </p>
        </div>
      </div>
    </section>
  )
}
