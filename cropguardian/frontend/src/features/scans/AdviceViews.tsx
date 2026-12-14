/**
 * Advice rendering shared by the scan result and the voice agent: the advice card, its sources,
 * read-aloud and the office card. Model and KB text is rendered as plain text only.
 */
import { BookOpen, ExternalLink, Phone, Volume2, VolumeX } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '../../components/ui/button'
import { Card, CardTitle } from '../../components/ui/card'
import { isLocale } from '../../i18n'
import { formatNumber } from '../../lib/format'
import type { Advice, Citation } from './api'

export function useSpeech() {
  const [speaking, setSpeaking] = useState(false)
  const supported = typeof window !== 'undefined' && 'speechSynthesis' in window
  useEffect(() => () => window.speechSynthesis?.cancel(), [])
  const speak = (text: string, lang: string) => {
    if (!supported) return
    window.speechSynthesis.cancel()
    const u = new SpeechSynthesisUtterance(text)
    u.lang = lang
    const base = lang.slice(0, 2).toLowerCase()
    const voice = window.speechSynthesis
      .getVoices?.()
      ?.find((v) => v.lang.toLowerCase().startsWith(base))
    if (voice) u.voice = voice
    u.rate = 0.9
    u.onend = () => setSpeaking(false)
    u.onerror = () => setSpeaking(false)
    setSpeaking(true)
    window.speechSynthesis.speak(u)
  }
  const stop = () => {
    window.speechSynthesis?.cancel()
    setSpeaking(false)
  }
  return { supported, speaking, speak, stop }
}

export function ListenButton({ text, className }: { text: string; className?: string }) {
  const { t } = useTranslation()
  const { supported, speaking, speak, stop } = useSpeech()
  if (!supported) return null
  return (
    <Button
      variant="secondary"
      size="sm"
      className={className}
      onClick={() => (speaking ? stop() : speak(text, 'bn-BD'))}
    >
      {speaking ? (
        <VolumeX className="h-5 w-5" aria-hidden="true" />
      ) : (
        <Volume2 className="h-5 w-5" aria-hidden="true" />
      )}
      {speaking ? t('cg.result.stop') : t('advice.listen')}
    </Button>
  )
}

export function OfficeCard() {
  const { t } = useTranslation()
  return (
    <Card>
      <div className="flex items-start gap-3">
        <Phone className="mt-1 h-6 w-6 shrink-0 text-primary" aria-hidden="true" />
        <div>
          <CardTitle>{t('cg.office.title')}</CardTitle>
          <p className="mt-1">{t('cg.office.body')}</p>
          <p className="mt-2 text-sm text-muted">{t('cg.office.brri')}</p>
        </div>
      </div>
    </Card>
  )
}

export function AdviceCard({
  advice,
  source,
  readText,
  listenClassName,
}: {
  advice: Advice
  source: 'llm' | 'static_card' | 'none'
  readText: string
  listenClassName?: string
}) {
  const { t, i18n } = useTranslation()
  const english = i18n.language === 'en' && advice.summary_en && advice.steps_en?.length
  return (
    <Card data-advice-source={source}>
      <div className="flex items-center justify-between gap-2">
        <CardTitle>{t('cg.result.stepsTitle')}</CardTitle>
        <ListenButton text={readText} className={listenClassName} />
      </div>
      <p className="mt-2 text-lg" lang="bn">
        {advice.summary_bn}
      </p>
      <ol className="mt-3 list-decimal space-y-2 ps-6 text-lg" lang="bn">
        {advice.steps_bn.map((step, i) => (
          <li key={i}>{step}</li>
        ))}
      </ol>
      {advice.when_to_seek_help_bn ? (
        <p className="mt-3" lang="bn">
          {advice.when_to_seek_help_bn}
        </p>
      ) : null}
      {english ? (
        <details className="mt-3" lang="en">
          <summary className="cursor-pointer font-medium">{t('cg.result.englishTitle')}</summary>
          <p className="mt-2">{advice.summary_en}</p>
          <ol className="mt-2 list-decimal space-y-1 ps-6">
            {advice.steps_en?.map((step, i) => (
              <li key={i}>{step}</li>
            ))}
          </ol>
          <p className="mt-2 text-sm text-muted">{t('cg.result.englishNote')}</p>
        </details>
      ) : null}
      <p className="mt-4 rounded-md border border-warning bg-warning-bg p-3 text-warning" lang="bn">
        {advice.safety_bn}
      </p>
      <p className="mt-3 text-sm text-muted">
        {source === 'static_card' ? t('cg.result.fromSource') : t('cg.result.fromLlm')}
      </p>
      <p className="mt-1 text-sm text-muted">{t('advice.basedOn')}</p>
    </Card>
  )
}

export function CitationsCard({ citations }: { citations: Citation[] }) {
  const { t, i18n } = useTranslation()
  const locale = isLocale(i18n.language) ? i18n.language : 'bn'
  if (citations.length === 0) return null
  return (
    <Card>
      <CardTitle>{t('cg.result.sourcesTitle')}</CardTitle>
      <ul className="mt-3 space-y-3">
        {citations.map((c) => (
          <li key={c.id} className="rounded-md border border-border p-3">
            <p className="flex items-start gap-2 font-medium">
              <BookOpen className="mt-1 h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
              <span>{c.title}</span>
            </p>
            <p className="mt-1 text-sm text-muted">
              {c.publisher}
              <span aria-hidden="true">{' · '}</span>
              {t('cg.result.page', { page: formatNumber(c.page, locale) })}
            </p>
            <blockquote className="mt-2 border-s-4 border-primary ps-3 text-sm" lang="bn">
              {c.excerpt}
            </blockquote>
            <a
              href={c.url}
              className="mt-2 inline-flex min-h-[44px] items-center gap-1 text-primary underline"
            >
              {t('cg.result.openSource')}
              <ExternalLink className="h-4 w-4" aria-hidden="true" />
            </a>
          </li>
        ))}
      </ul>
    </Card>
  )
}
