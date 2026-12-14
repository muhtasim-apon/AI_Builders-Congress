import { act, renderHook } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useTurnEvents, voiceKeys, type VoiceTurn } from './api'

type Listener = (event: Event) => void

class FakeEventSource {
  static last: FakeEventSource | null = null
  url: string
  closed = false
  listeners = new Map<string, Listener[]>()
  constructor(url: string) {
    this.url = url
    FakeEventSource.last = this
  }
  addEventListener(name: string, fn: Listener) {
    this.listeners.set(name, [...(this.listeners.get(name) ?? []), fn])
  }
  close() {
    this.closed = true
  }
  emit(name: string, data?: string) {
    const event = data === undefined ? new Event(name) : new MessageEvent(name, { data })
    for (const fn of this.listeners.get(name) ?? []) fn(event)
  }
}

const turnJson = (status: string) =>
  JSON.stringify({
    id: 't1',
    conversation_id: 'c1',
    seq: 1,
    status,
    input: 'text',
    transcript: 'পাতায় দাগ',
    action: status === 'done' ? 'not_sure' : null,
    question: null,
    diagnosis: null,
    advice: null,
    advice_source: null,
    citations: [],
    escalation: null,
    error_code: null,
    reviewed_by_agronomist: false,
    synthetic: false,
    created_at: '2026-12-14T00:00:00Z',
  })

function setup(id: string | undefined) {
  const client = new QueryClient()
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  const hook = renderHook(() => useTurnEvents(id), { wrapper })
  return { client, hook }
}

describe('useTurnEvents (live updates, D-054)', () => {
  beforeEach(() => {
    FakeEventSource.last = null
    vi.stubGlobal('EventSource', FakeEventSource)
  })
  afterEach(() => vi.unstubAllGlobals())

  it('opens the turn stream and writes each status into the query cache', () => {
    const { client, hook } = setup('t1')
    const source = FakeEventSource.last!
    expect(source.url).toBe('/api/v1/voice/turns/t1/events')
    act(() => source.emit('open'))
    expect(hook.result.current).toBe(true)
    act(() => source.emit('status', turnJson('transcribed')))
    expect(client.getQueryData<VoiceTurn>(voiceKeys.turn('t1'))?.status).toBe('transcribed')
    act(() => source.emit('status', turnJson('done')))
    expect(client.getQueryData<VoiceTurn>(voiceKeys.turn('t1'))?.status).toBe('done')
    expect(source.closed).toBe(true)
    expect(hook.result.current).toBe(false)
  })

  it.each(['error', 'timeout'])('falls back to polling on %s', (name) => {
    const { hook } = setup('t1')
    const source = FakeEventSource.last!
    act(() => source.emit('open'))
    act(() => source.emit(name))
    expect(source.closed).toBe(true)
    expect(hook.result.current).toBe(false)
  })

  it('a malformed frame closes the stream instead of breaking the screen', () => {
    const { client, hook } = setup('t1')
    const source = FakeEventSource.last!
    act(() => source.emit('open'))
    act(() => source.emit('status', '{not json'))
    expect(source.closed).toBe(true)
    expect(hook.result.current).toBe(false)
    expect(client.getQueryData(voiceKeys.turn('t1'))).toBeUndefined()
  })

  it('does nothing without a turn id or without EventSource', () => {
    setup(undefined)
    expect(FakeEventSource.last).toBeNull()
    vi.unstubAllGlobals()
    vi.stubGlobal('EventSource', undefined)
    const { hook } = setup('t1')
    expect(hook.result.current).toBe(false)
  })

  it('closes the stream when the screen leaves', () => {
    const { hook } = setup('t1')
    const source = FakeEventSource.last!
    hook.unmount()
    expect(source.closed).toBe(true)
  })
})
