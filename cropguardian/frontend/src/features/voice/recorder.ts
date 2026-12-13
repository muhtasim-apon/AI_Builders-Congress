/**
 * Microphone recording for the voice agent. Records with MediaRecorder in a format the server
 * accepts (`audio_types` from /voice/status: webm/opus on Android Chrome, mp4 on Safari) and uploads
 * it as recorded, with no conversion. Audio never touches storage here; it lives in memory until it
 * is uploaded or discarded.
 */
export type MicError = 'denied' | 'no_device' | 'unsupported' | 'too_short'

export class RecorderError extends Error {
  readonly reason: MicError
  constructor(reason: MicError) {
    super(reason)
    this.reason = reason
  }
}

// Preferred first; the codec suffix is only a recorder hint, the upload is labelled with the base type
const TYPES = [
  'audio/webm;codecs=opus',
  'audio/webm',
  'audio/mp4',
  'audio/ogg;codecs=opus',
  'audio/ogg',
]
const MIN_MS = 500

export function micSupported(): boolean {
  return (
    typeof window !== 'undefined' &&
    typeof window.MediaRecorder !== 'undefined' &&
    !!navigator.mediaDevices?.getUserMedia
  )
}

const baseType = (type: string) => (type.split(';')[0] ?? '').trim().toLowerCase()

/** The first recorder format this phone supports that the server also accepts, or undefined. */
export function pickType(accepted: readonly string[]): string | undefined {
  const ok = new Set(accepted.map(baseType))
  return TYPES.find((t) => ok.has(baseType(t)) && MediaRecorder.isTypeSupported(t))
}

function micError(err: unknown): RecorderError {
  const name = err instanceof DOMException ? err.name : ''
  if (name === 'NotAllowedError' || name === 'SecurityError') return new RecorderError('denied')
  if (name === 'NotFoundError' || name === 'OverconstrainedError')
    return new RecorderError('no_device')
  return new RecorderError('unsupported')
}

export interface Recording {
  /** Resolves with the recording once `stop()` is called or the time limit is reached. */
  done: Promise<Blob>
  stop: () => void
  cancel: () => void
}

/** Ask for the microphone and start recording. Stops by itself after `maxSeconds`. */
export async function startRecording(
  maxSeconds: number,
  accepted: readonly string[],
): Promise<Recording> {
  if (!micSupported()) throw new RecorderError('unsupported')
  const type = pickType(accepted)
  if (!type) throw new RecorderError('unsupported')
  let stream: MediaStream
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true })
  } catch (err) {
    throw micError(err)
  }
  const recorder = new MediaRecorder(stream, { mimeType: type })
  const chunks: Blob[] = []
  let cancelled = false
  let startedAt = 0
  const release = () => stream.getTracks().forEach((track) => track.stop())
  const done = new Promise<Blob>((resolve, reject) => {
    recorder.ondataavailable = (e) => {
      if (e.data.size > 0) chunks.push(e.data)
    }
    recorder.onstop = () => {
      release()
      const blob = new Blob(chunks, { type: baseType(recorder.mimeType || type) })
      if (cancelled || performance.now() - startedAt < MIN_MS || blob.size === 0) {
        reject(new RecorderError('too_short'))
        return
      }
      resolve(blob)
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
  startedAt = performance.now()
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
