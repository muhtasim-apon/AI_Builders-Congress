import { describe, expect, it } from 'vitest'
import { cn } from './cn'

describe('cn (class merge)', () => {
  it('keeps the text colour next to a token font size', () => {
    for (const size of ['text-button', 'text-button-lg', 'text-card', 'text-stat']) {
      expect(cn('text-primary-on', size)).toBe(`text-primary-on ${size}`)
    }
  })

  it('a later token font size replaces an earlier font size, not the colour', () => {
    expect(cn('text-sm text-muted', 'text-card')).toBe('text-muted text-card')
  })

  it('still resolves conflicting colours and ignores empty input', () => {
    expect(cn('text-muted', 'text-primary')).toBe('text-primary')
    expect(cn(undefined, false, '')).toBe('')
  })
})
