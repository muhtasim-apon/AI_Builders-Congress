import { render, screen } from '@testing-library/react'
import { afterEach, beforeAll, describe, expect, it } from 'vitest'
import { i18n, initI18n } from '../../i18n'
import { AdviceCard } from './AdviceViews'
import type { Advice } from './api'

const BASE: Advice = {
  summary_bn: 'এটি ব্লাস্ট রোগ হতে পারে।',
  steps_bn: ['জমি দেখুন।'],
  chemical: null,
  safety_bn: 'কৃষি অফিসে কথা বলুন।',
  citations: ['c1'],
}
const V3: Advice = {
  ...BASE,
  when_to_seek_help_bn: 'ক্ষতি বাড়লে কৃষি অফিসে যান।',
  summary_en: 'This may be rice blast.',
  steps_en: ['Check the field.'],
}
const show = (advice: Advice) => render(<AdviceCard advice={advice} source="llm" readText="" />)

describe('AdviceCard', () => {
  beforeAll(() => {
    initI18n('bn')
  })
  afterEach(() => i18n.changeLanguage('bn'))

  it('still shows advice stored in the old format', async () => {
    await i18n.changeLanguage('en')
    show(BASE)
    expect(screen.getByText('জমি দেখুন।')).toBeInTheDocument()
    expect(screen.queryByText('Read in English')).not.toBeInTheDocument()
  })

  it('shows when to seek help, and English only on the English screen', async () => {
    await i18n.changeLanguage('bn')
    const { unmount } = show(V3)
    expect(screen.getByText('ক্ষতি বাড়লে কৃষি অফিসে যান।')).toBeInTheDocument()
    expect(screen.queryByText('Check the field.')).not.toBeInTheDocument()
    unmount()
    await i18n.changeLanguage('en')
    show(V3)
    expect(screen.getByText('Check the field.')).toBeInTheDocument()
    expect(screen.getByText(/no one has checked it/)).toBeInTheDocument()
  })
})
