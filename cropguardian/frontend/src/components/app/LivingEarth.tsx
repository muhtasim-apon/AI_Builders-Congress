import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useUiPrefs } from '../../lib/uiPrefs'
import { cn } from '../../lib/cn'

/** Pause decorative motion offscreen and while the document is hidden. */
export function AtmosphericGradient({
  children,
  className,
}: {
  children?: ReactNode
  className?: string
}) {
  const ref = useRef<HTMLDivElement>(null)
  const [prefs] = useUiPrefs()
  const saveData =
    typeof navigator !== 'undefined' &&
    (navigator as Navigator & { connection?: { saveData?: boolean } }).connection?.saveData
  const loopsAllowed = !prefs.reducedMotion && !saveData
  const [active, setActive] = useState(false)
  useEffect(() => {
    const node = ref.current
    if (!node || typeof IntersectionObserver === 'undefined') return
    let visible = false
    const update = () => setActive(visible && !document.hidden)
    const observer = new IntersectionObserver(([entry]) => {
      visible = Boolean(entry?.isIntersecting)
      update()
    })
    observer.observe(node)
    document.addEventListener('visibilitychange', update)
    return () => {
      observer.disconnect()
      document.removeEventListener('visibilitychange', update)
    }
  }, [])
  return (
    <div
      ref={ref}
      className={cn('earth-atmosphere', className)}
      data-active={active && loopsAllowed}
    >
      {children}
    </div>
  )
}

export function LivingFieldContours({ className }: { className?: string }) {
  return (
    <svg
      className={cn('earth-contours', className)}
      viewBox="0 0 1200 500"
      fill="none"
      aria-hidden="true"
      preserveAspectRatio="xMidYMid slice"
    >
      {Array.from({ length: 14 }, (_, i) => (
        <path
          key={i}
          d={`M-100 ${190 + i * 18} C160 ${-100 + i * 24}, 320 ${510 + i * 14}, 640 ${220 + i * 15} S1000 ${-70 + i * 22}, 1350 ${80 + i * 22}`}
        />
      ))}
    </svg>
  )
}

/** Rice blade and panicle linework, not a logo or diagnostic evidence. */
export function BotanicalGrowth({ className }: { className?: string }) {
  return (
    <svg
      className={cn('earth-botanical', className)}
      viewBox="0 0 300 420"
      fill="none"
      aria-hidden="true"
    >
      <path
        className="earth-stem"
        d="M120 410Q155 260 166 105Q175 53 242 40M143 310Q55 260 39 159Q123 193 143 310M155 252Q227 226 265 123Q174 152 155 252M163 182Q102 135 107 63Q154 97 163 182"
      />
      <path d="M166 107Q207 122 245 92M176 81Q219 94 262 65M191 59Q228 66 267 42" />
      {[0, 1, 2, 3, 4, 5].map((i) => (
        <g key={i} transform={`translate(${183 + i * 12} ${55 - i * 3}) rotate(${20 + i * 7})`}>
          <ellipse rx="4" ry="10" />
          <ellipse cx="10" cy="21" rx="4" ry="10" />
          <ellipse cx="12" cy="45" rx="4" ry="10" />
        </g>
      ))}
      <path className="earth-veins" d="M143 310L39 159M155 252L265 123M163 182L107 63" />
    </svg>
  )
}

export function RiceVeinPattern() {
  return (
    <svg className="earth-leaf" viewBox="0 0 200 300" fill="none" aria-hidden="true">
      <path d="M45 270Q10 100 165 20Q202 193 45 270ZM45 270L165 20" />
      {[0, 1, 2, 3, 4, 5].map((i) => (
        <path key={i} d={`M${65 + i * 14} ${230 - i * 31}l-27 -46m27 46l49 -8`} />
      ))}
    </svg>
  )
}

export function IntelligenceNetwork() {
  return (
    <svg className="earth-network" viewBox="0 0 400 280" fill="none" aria-hidden="true">
      <path d="M45 190L115 85L210 160L310 55L355 205L210 160L175 245L45 190M115 85L310 55M175 245L355 205" />
      {[
        [45, 190],
        [115, 85],
        [210, 160],
        [310, 55],
        [355, 205],
        [175, 245],
      ].map(([x = 0, y = 0], i) => (
        <g key={x}>
          <circle cx={x} cy={y} r="7" />
          <GeographicPulse cx={x} cy={y} delayStep={i} />
        </g>
      ))}
    </svg>
  )
}

/**
 * Ripple rings for a point on a map or network (800-1200 ms, spec motion catalogue). Decorative only:
 * it marks where to look, never a case count, severity or exact location.
 */
export function GeographicPulse({
  cx,
  cy,
  r = 17,
  delayStep = 0,
}: {
  cx: number
  cy: number
  r?: number
  /** Staggers neighbouring pulses so they do not beat in unison. */
  delayStep?: number
}) {
  return (
    <circle
      className="earth-pulse"
      cx={cx}
      cy={cy}
      r={r}
      style={{ animationDelay: `calc(var(--duration-pulse) * ${(delayStep % 4) * 0.25})` }}
    />
  )
}

/** The sweep is active only during a real pending request; never displays invented progress. */
export function CropScanAnimation({ active = false }: { active?: boolean }) {
  return (
    <AtmosphericGradient className={cn('earth-scan-art', active && 'is-scanning')}>
      <RiceVeinPattern />
      <span className="earth-scan-line" />
      <span className="earth-frame" />
    </AtmosphericGradient>
  )
}

export function SectionReveal({
  children,
  className,
}: {
  children: ReactNode
  className?: string
}) {
  return (
    <AtmosphericGradient className={cn('earth-reveal', className)}>{children}</AtmosphericGradient>
  )
}

export interface VideoSource {
  src: string
  type: 'video/webm' | 'video/mp4'
}

/**
 * Muted ambient loop with the licensed still as poster and fallback. The still is shown instead of
 * the video when no licensed footage exists (`sources` empty), when motion is reduced or when the
 * browser asks to save data, so the page never depends on a video download.
 */
export function ResponsiveVideo({
  sources,
  className,
  eager = false,
}: {
  sources: readonly VideoSource[]
  className?: string
  eager?: boolean
}) {
  const [prefs] = useUiPrefs()
  const saveData =
    typeof navigator !== 'undefined' &&
    (navigator as Navigator & { connection?: { saveData?: boolean } }).connection?.saveData
  const osReduced =
    typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  if (sources.length === 0 || prefs.reducedMotion || saveData || osReduced) {
    return <FieldPhotograph className={className} eager={eager} />
  }
  return (
    <video
      className={cn('earth-field-photo', className)}
      poster="/media/bangladesh-field-1280.webp"
      autoPlay
      muted
      loop
      playsInline
      preload="metadata"
      aria-hidden="true"
    >
      {sources.map((source) => (
        <source key={source.src} src={source.src} type={source.type} />
      ))}
    </video>
  )
}

/**
 * Licensed hero footage. Empty until a licensed Bangladesh rice-field clip is acquired and recorded
 * in ASSET_CREDITS.md; until then ResponsiveVideo shows the licensed photograph.
 */
export const HERO_VIDEO_SOURCES: readonly VideoSource[] = []

/** Licensed still fallback; no unlicensed stock footage or unnecessary video downloads. */
export function FieldPhotograph({
  className,
  eager = false,
}: {
  className?: string
  eager?: boolean
}) {
  return (
    <img
      className={cn('earth-field-photo', className)}
      src="/media/bangladesh-field-1280.webp"
      srcSet="/media/bangladesh-field-640.webp 640w, /media/bangladesh-field-1280.webp 1280w, /media/bangladesh-field-1920.webp 1920w"
      sizes="100vw"
      width="1920"
      height="1280"
      alt=""
      loading={eager ? 'eager' : 'lazy'}
      fetchPriority={eager ? 'high' : 'auto'}
      decoding="async"
    />
  )
}
