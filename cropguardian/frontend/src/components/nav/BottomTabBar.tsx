import { motion } from 'framer-motion'
import { FARMER_TABS } from './farmerTabs'
import { useId } from 'react'
import { useTranslation } from 'react-i18next'
import { NavLink } from 'react-router-dom'
import { duration, ease, instantTransition } from '../../design/motion'
import { useMotionPolicy } from '../../design/useMotion'
import { cn } from '../../lib/cn'

/**
 * Farmer bottom tab bar: 64 px plus the device safe area, centred 480 px column on large screens.
 * The active tab shows a sliding indicator (one element moving between tabs, 200 ms). Icons never
 * stand alone: every tab has a visible label (spec 15.5.2).
 */
export function BottomTabBar() {
  const { t } = useTranslation()
  const { reduced } = useMotionPolicy()
  const group = useId()
  const transition = reduced ? instantTransition : { duration: duration.base, ease: ease.standard }
  return (
    <nav
      aria-label={t('navShell.tabs')}
      className="earth-farmer-bottom fixed inset-x-3 bottom-[calc(12px+env(safe-area-inset-bottom))] z-40 mx-auto max-w-[456px] rounded-full bg-primary px-2 shadow-lg"
    >
      {/* min-h: labels follow the text-size setting, so the bar grows rather than overlapping icons. */}
      <ul className="grid min-h-[68px] grid-cols-5 items-center py-1">
        {FARMER_TABS.map((tab) => {
          const Icon = tab.icon
          return (
            <li key={tab.to} className="flex justify-center">
              <NavLink
                to={tab.to}
                end={tab.end}
                className={({ isActive }) =>
                  cn(
                    'relative flex w-full flex-col items-center justify-center gap-0.5 text-xs font-medium leading-tight',
                    'transition-colors duration-fast ease-standard',
                    'min-h-[56px] rounded-full',
                    // Full-opacity labels keep 4.5:1 on paddy green; the sliding pill and weight mark the active tab.
                    isActive ? 'text-primary-on font-semibold' : 'text-primary-on',
                  )
                }
              >
                {({ isActive }) => (
                  <>
                    {tab.primary ? (
                      <span
                        className={cn(
                          'flex h-11 w-11 items-center justify-center rounded-full bg-[var(--harvest-gold)] text-[var(--obsidian)]',
                          'shadow-md transition-transform duration-fast ease-standard',
                          'motion-ok:active:scale-95',
                        )}
                      >
                        <Icon className="h-6 w-6" aria-hidden="true" />
                      </span>
                    ) : (
                      <>
                        {isActive ? (
                          <motion.span
                            layoutId={`tab-pill-${group}`}
                            transition={transition}
                            className="absolute inset-x-1 inset-y-1 rounded-full bg-primary-hover"
                            aria-hidden="true"
                          />
                        ) : null}
                        <Icon className="relative h-5 w-5" aria-hidden="true" />
                      </>
                    )}
                    <span className="relative text-xs leading-tight">{t(tab.label)}</span>
                  </>
                )}
              </NavLink>
            </li>
          )
        })}
      </ul>
    </nav>
  )
}
