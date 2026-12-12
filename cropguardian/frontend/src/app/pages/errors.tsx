import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { ShieldAlert, Compass } from 'lucide-react'

export function ForbiddenPage() {
  const { t } = useTranslation()
  return (
    <section className="earth-error-page rounded-xl border border-border bg-surface p-8 sm:p-12">
      <ShieldAlert className="mb-6 h-12 w-12 text-warning" aria-hidden="true" />
      <h1>{t('errors.forbiddenTitle')}</h1>
      <p className="mt-2 text-muted">{t('errors.forbidden')}</p>
      <Link to="/" className="mt-6 inline-flex min-h-[48px] items-center text-primary underline">
        {t('errors.goHome')}
      </Link>
    </section>
  )
}

export function NotFoundPage() {
  const { t } = useTranslation()
  return (
    <section className="earth-error-page rounded-xl border border-border bg-surface p-8 sm:p-12">
      <Compass className="mb-6 h-12 w-12 text-primary" aria-hidden="true" />
      <h1>{t('errors.notFoundTitle')}</h1>
      <p className="mt-2 text-muted">{t('errors.notFound')}</p>
      <Link to="/" className="mt-6 inline-flex min-h-[48px] items-center text-primary underline">
        {t('errors.goHome')}
      </Link>
    </section>
  )
}
