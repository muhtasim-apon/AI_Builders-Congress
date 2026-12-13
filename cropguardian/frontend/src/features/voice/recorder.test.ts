import { afterEach, describe, expect, it, vi } from 'vitest'
import { RecorderError, micSupported, pickType, startRecording } from './recorder'

class FakeRecorder {
  static isTypeSupported = (t: string) => t === 'audio/webm'
  state = 'inactive'
  mimeType = 'audio/webm'
  ondataavailable: ((e: { data: Blob }) => void) | null = null
  onstop: (() => void) | null = null
  onerror: (() => void) | null = null
  start() {
    this.state = 'recording'
  }
  stop() {
    this.state = 'inactive'
    this.ondataavailable?.({ data: new Blob(['opus-bytes'], { type: 'audio/webm' }) })
    this.onstop?.()
  }
}

function install(getUserMedia: () => Promise<MediaStream>) {
  vi.stubGlobal('MediaRecorder', FakeRecorder)
  Object.defineProperty(navigator, 'mediaDevices', {
    value: { getUserMedia },
    configurable: true,
  })
}

const WEBM = ['audio/webm']

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  Object.defineProperty(navigator, 'mediaDevices', { value: undefined, configurable: true })
})

describe('startRecording', () => {
  it('says unsupported when the phone has no MediaRecorder', async () => {
    expect(micSupported()).toBe(false)
    await expect(startRecording(30, WEBM)).rejects.toMatchObject({ reason: 'unsupported' })
  })

  it.each([
    ['NotAllowedError', 'denied'],
    ['SecurityError', 'denied'],
    ['NotFoundError', 'no_device'],
    ['AbortError', 'unsupported'],
  ])('maps %s from the browser to %s', async (name, reason) => {
    install(() => Promise.reject(new DOMException('x', name)))
    const err = await startRecording(30, WEBM).catch((e: unknown) => e)
    expect(err).toBeInstanceOf(RecorderError)
    expect((err as RecorderError).reason).toBe(reason)
  })

  it('releases the microphone and rejects quietly when cancelled', async () => {
    const stopTrack = vi.fn()
    install(() =>
      Promise.resolve({ getTracks: () => [{ stop: stopTrack }] } as unknown as MediaStream),
    )
    const rec = await startRecording(30, WEBM)
    rec.cancel()
    await expect(rec.done).rejects.toMatchObject({ reason: 'too_short' })
    expect(stopTrack).toHaveBeenCalled()
  })

  it('uploads what the phone recorded, labelled with the base type, without conversion', async () => {
    install(() => Promise.resolve({ getTracks: () => [] } as unknown as MediaStream))
    const now = vi.spyOn(performance, 'now').mockReturnValue(1_000)
    const rec = await startRecording(30, WEBM)
    expect(rec.level?.()).toBe(0) // no Web Audio here: the rings stay still instead of failing
    now.mockReturnValue(2_500)
    rec.stop()
    const pieces = await rec.done
    expect(pieces).toHaveLength(1)
    expect(pieces[0]?.type).toBe('audio/webm')
    expect(await pieces[0]?.text()).toBe('opus-bytes')
  })

  it('records a long question as complete pieces of segmentSeconds each, then stops at the limit', async () => {
    vi.useFakeTimers()
    const stopTrack = vi.fn()
    install(() =>
      Promise.resolve({ getTracks: () => [{ stop: stopTrack }] } as unknown as MediaStream),
    )
    const now = vi.spyOn(performance, 'now').mockReturnValue(1_000)
    const rec = await startRecording(70, WEBM, 28)
    now.mockReturnValue(80_000)
    await vi.advanceTimersByTimeAsync(70_000) // 28 s + 28 s + 14 s, then the 70 s limit
    const pieces = await rec.done
    expect(pieces).toHaveLength(3) // each piece is its own file, under the 30 s speech limit
    expect(pieces.every((p) => p.type === 'audio/webm')).toBe(true)
    expect(stopTrack).toHaveBeenCalled() // the microphone is released once, at the end
  })

  it('a tap shorter than half a second is "too short", not an upload', async () => {
    install(() => Promise.resolve({ getTracks: () => [] } as unknown as MediaStream))
    vi.spyOn(performance, 'now').mockReturnValue(1_000)
    const rec = await startRecording(30, WEBM)
    rec.stop()
    await expect(rec.done).rejects.toMatchObject({ reason: 'too_short' })
  })

  it('says unsupported when the phone records no format the server accepts', async () => {
    install(() => Promise.resolve({ getTracks: () => [] } as unknown as MediaStream))
    await expect(startRecording(30, ['audio/mp4'])).rejects.toMatchObject({
      reason: 'unsupported',
    })
    await expect(startRecording(30, [])).rejects.toMatchObject({ reason: 'unsupported' })
  })
})

describe('pickType', () => {
  it('matches on the base type and keeps the preferred codec hint', () => {
    vi.stubGlobal('MediaRecorder', FakeRecorder)
    expect(pickType(['audio/WEBM', 'audio/wav'])).toBe('audio/webm')
    expect(pickType(['audio/wav'])).toBeUndefined()
  })
})
