import { afterEach, describe, expect, it, vi } from 'vitest'
import { RecorderError, micSupported, startRecording } from './recorder'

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

afterEach(() => {
  vi.unstubAllGlobals()
  Object.defineProperty(navigator, 'mediaDevices', { value: undefined, configurable: true })
})

describe('startRecording', () => {
  it('says unsupported when the phone has no MediaRecorder', async () => {
    expect(micSupported()).toBe(false)
    await expect(startRecording(30)).rejects.toMatchObject({ reason: 'unsupported' })
  })

  it.each([
    ['NotAllowedError', 'denied'],
    ['SecurityError', 'denied'],
    ['NotFoundError', 'no_device'],
    ['AbortError', 'unsupported'],
  ])('maps %s from the browser to %s', async (name, reason) => {
    install(() => Promise.reject(new DOMException('x', name)))
    const err = await startRecording(30).catch((e: unknown) => e)
    expect(err).toBeInstanceOf(RecorderError)
    expect((err as RecorderError).reason).toBe(reason)
  })

  it('releases the microphone and rejects quietly when cancelled', async () => {
    const stopTrack = vi.fn()
    install(() =>
      Promise.resolve({ getTracks: () => [{ stop: stopTrack }] } as unknown as MediaStream),
    )
    const rec = await startRecording(30)
    rec.cancel()
    await expect(rec.done).rejects.toMatchObject({ reason: 'too_short' })
    expect(stopTrack).toHaveBeenCalled()
  })

  it('cannot decode without Web Audio (jsdom) and reports it instead of hanging', async () => {
    install(() => Promise.resolve({ getTracks: () => [] } as unknown as MediaStream))
    const rec = await startRecording(30)
    rec.stop()
    await expect(rec.done).rejects.toMatchObject({ reason: 'unsupported' })
  })
})
