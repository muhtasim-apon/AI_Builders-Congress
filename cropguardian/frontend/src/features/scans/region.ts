import { DIVISIONS } from './api'

export const REGION_KEY = 'cg.region'

/** The farmer's last chosen division (coarse location only; the app never asks for GPS). */
export function savedRegion(): string {
  try {
    const value = window.localStorage.getItem(REGION_KEY) // forbidden-ok: division is a coarse UI preference (D-032)
    return value && (DIVISIONS as readonly string[]).includes(value) ? value : 'BD-C'
  } catch {
    return 'BD-C'
  }
}
