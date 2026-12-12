import { clsx, type ClassValue } from 'clsx'
import { extendTailwindMerge } from 'tailwind-merge'

/**
 * tailwind-merge must know the token font sizes from tailwind.config.ts: an unknown `text-*` class is
 * treated as a text colour, so `text-button` would silently drop `text-primary-on` and turn button
 * labels dark on green.
 */
const twMerge = extendTailwindMerge({
  extend: { classGroups: { 'font-size': [{ text: ['button', 'button-lg', 'card', 'stat'] }] } },
})

/** Join class names, letting later Tailwind classes override earlier conflicting ones. */
export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs))
}
