import {
  Camera,
  BookOpen,
  ShieldCheck,
  WifiOff,
  ArrowRight,
  Leaf,
  ScanLine,
  Bell,
} from 'lucide-react'
import { Link } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import {
  AtmosphericGradient,
  BotanicalGrowth,
  CropScanAnimation,
  HERO_VIDEO_SOURCES,
  IntelligenceNetwork,
  LivingFieldContours,
  ResponsiveVideo,
  SectionReveal,
} from '../../components/app/LivingEarth'

/** Public introduction describes actual functionality, with a real demo entry rather than fake results. */
export function Landing() {
  const { t } = useTranslation()
  return (
    <>
      <section className="earth-hero">
        <ResponsiveVideo sources={HERO_VIDEO_SOURCES} eager />
        <div className="earth-hero-content">
          <div className="earth-hero-label">
            <Leaf aria-hidden="true" />
            {t('earth.tagline')}
          </div>
          <h1>{t('earth.heroTitle')}</h1>
          <p>{t('earth.heroBody')}</p>
          <div className="earth-actions">
            <Link className="earth-gold-button" to="/app/scan">
              <Camera aria-hidden="true" />
              {t('earth.scanCta')}
            </Link>
            <a className="earth-outline-button" href="#how">
              {t('nav.howItWorks')}
              <ArrowRight aria-hidden="true" />
            </a>
          </div>
          <div className="earth-hero-bottom">
            <span>
              <ShieldCheck aria-hidden="true" />
              {t('earth.cited')}
            </span>
            <span>
              <WifiOff aria-hidden="true" />
              {t('earth.offline')}
            </span>
          </div>
        </div>
      </section>
      <SectionReveal className="earth-section">
        <div id="how">
          <h2>{t('earth.howTitle')}</h2>
          <p className="earth-section-lead">{t('earth.howBody')}</p>
        </div>
        <div className="earth-steps">
          {[
            { icon: Camera, key: 'photo' },
            { icon: ScanLine, key: 'understand' },
            { icon: BookOpen, key: 'act' },
          ].map(({ icon: Icon, key }) => (
            <article className="earth-step" key={key}>
              <Icon aria-hidden="true" />
              <h3>{t(`earth.steps.${key}.title`)}</h3>
              <p>{t(`earth.steps.${key}.body`)}</p>
            </article>
          ))}
        </div>
      </SectionReveal>
      <section className="earth-intelligence">
        <AtmosphericGradient className="earth-section">
          <LivingFieldContours />
          <div className="relative">
            <h2>{t('earth.networkTitle')}</h2>
            <p className="earth-section-lead">{t('earth.networkBody')}</p>
            <div className="earth-actions">
              <Link className="earth-outline-button" to="/demo">
                <Bell aria-hidden="true" />
                {t('nav.tryDemo')}
              </Link>
            </div>
          </div>
          <IntelligenceNetwork />
        </AtmosphericGradient>
      </section>
      <SectionReveal className="earth-section earth-editorial">
        <CropScanAnimation />
        <div>
          <h2>{t('earth.demoTitle')}</h2>
          <p className="earth-section-lead">{t('earth.demoBody')}</p>
          <div className="earth-actions">
            <Link to="/demo" className="earth-gold-button">
              {t('nav.tryDemo')}
              <ArrowRight aria-hidden="true" />
            </Link>
          </div>
          <p className="mt-5 text-sm text-muted">{t('landing.demoNotice')}</p>
        </div>
      </SectionReveal>
      <section className="earth-section earth-editorial">
        <div>
          <h2>{t('earth.trustTitle')}</h2>
          <p className="earth-section-lead">{t('earth.trustBody')}</p>
          <Link
            className="mt-5 inline-flex min-h-[48px] items-center gap-2 text-primary underline"
            to="/trust"
          >
            {t('cg.more.trust')}
            <ArrowRight aria-hidden="true" />
          </Link>
        </div>
        <ul className="earth-trust-points">
          {['uncertainty', 'privacy', 'sources'].map((key) => (
            <li key={key}>
              <ShieldCheck aria-hidden="true" />
              <span>{t(`earth.trust.${key}`)}</span>
            </li>
          ))}
        </ul>
      </section>
      <section className="earth-closing">
        <BotanicalGrowth />
        <div className="earth-section">
          <h2>{t('earth.closingTitle')}</h2>
          <p className="earth-section-lead">{t('earth.closingBody')}</p>
          <div className="earth-actions">
            <Link to="/app/scan" className="earth-gold-button">
              <Camera aria-hidden="true" />
              {t('earth.scanCta')}
            </Link>
          </div>
        </div>
      </section>
    </>
  )
}
