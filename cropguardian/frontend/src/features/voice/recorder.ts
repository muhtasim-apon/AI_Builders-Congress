/**
 * Microphone recording for the voice agent. Records with MediaRecorder (whatever the phone supports:
 * webm/opus on Android Chrome, mp4 on Safari), then decodes and resamples to 16 kHz mono WAV on the
 * phone. Audio never touches storage here; it lives in memory until it is uploaded or discarded.
 */
import { encodeWav, WAV_RATE } from './wav'

export type MicError = 'denied' | 'no_device' | 'unsupported' | 'too_short' | 'decode_failed'

export class RecorderError extends Error {
  readonly reason: MicError
  constructor(reason: MicError) {
    super(reason)
    this.reason = reason
  }
}

const TYPES = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus']
const MIN_SECONDS = 0.5

export function micSupported(): boolean {
  return (
    typeof window !== 'undefined' &&
    typeof window.MediaRecorder !== 'undefined' &&
    !!navigator.mediaDevices?.getUserMedia
  )
}

function pickType(): string {
  return TYPES.find((t) => MediaRecorder.isTypeSupported(t)) ?? ''
}

function micError(err: unknown): RecorderError {
  const name = err instanceof DOMException ? err.name : ''
  if (name === 'NotAllowedError' || name === 'SecurityError') return new RecorderError('denied')
  if (name === 'NotFoundError' || name === 'OverconstrainedError')
    return new RecorderError('no_device')
  return new RecorderError('unsupported')
}

/** Decode any recorded blob and resample it to 16 kHz mono PCM WAV. */
export async function toWav16k(blob: Blob): Promise<Blob> {
  const Ctx =
    window.AudioContext ??
    (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext
  if (!Ctx || typeof OfflineAudioContext === 'undefined') throw new RecorderError('unsupported')
  const ctx = new Ctx()
  let decoded: AudioBuffer
  try {
    decoded = await ctx.decodeAudioData(await blob.arrayBuffer())
  } catch {
    throw new RecorderError('decode_failed')
  } finally {
    void ctx.close()
  }
  if (decoded.duration < MIN_SECONDS) throw new RecorderError('too_short')
  const offline = new OfflineAudioContext(1, Math.ceil(decoded.duration * WAV_RATE), WAV_RATE)
  const source = offline.createBufferSource()
  source.buffer = decoded
  source.connect(offline.destination)
  source.start()
  const rendered = await offline.startRendering()
  return encodeWav(rendered.getChannelData(0))
}

export interface Recording {
  /** Resolves with the WAV once `stop()` is called or the time limit is reached. */
  done: Promise<Blob>
  stop: () => void
  cancel: () => void
}

/** Ask for the microphone and start recording. Stops by itself after `maxSeconds`. */
export async function startRecording(maxSeconds: number): Promise<Recording> {
  if (!micSupported()) throw new RecorderError('unsupported')
  let stream: MediaStream
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true })
  } catch (err) {
    throw micError(err)
  }
  const type = pickType()
  const recorder = new MediaRecorder(stream, type ? { mimeType: type } : undefined)
  const chunks: Blob[] = []
  let cancelled = false
  const release = () => stream.getTracks().forEach((track) => track.stop())
  const done = new Promise<Blob>((resolve, reject) => {
    recorder.ondataavailable = (e) => {
      if (e.data.size > 0) chunks.push(e.data)
    }
    recorder.onstop = () => {
      release()
      if (cancelled) {
        reject(new RecorderError('too_short'))
        return
      }
      toWav16k(new Blob(chunks, { type: recorder.mimeType || type })).then(resolve, reject)
    }
    recorder.onerror = () => {
      release()
      reject(new RecorderError('unsupported'))
    }
  })
  const timer = setTimeout(
    () => recorder.state === 'recording' && recorder.stop(),
    maxSeconds * 1000,
  )
  recorder.start()
  return {
    done,
    stop: () => {
      clearTimeout(timer)
      if (recorder.state === 'recording') recorder.stop()
    },
    cancel: () => {
      cancelled = true
      clearTimeout(timer)
      if (recorder.state === 'recording') recorder.stop()
      else release()
    },
  }
}
