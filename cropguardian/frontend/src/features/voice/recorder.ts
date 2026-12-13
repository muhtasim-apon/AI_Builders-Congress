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
  /** Resolves with the recorded pieces (each a complete file of at most `segmentSeconds`) once
   * `stop()` is called or the time limit is reached. */
  done: Promise<Blob[]>
  stop: () => void
  cancel: () => void
  /** How loud the microphone is right now, 0 (silence) to 1, from the live audio; 0 if unknown. */
  level?: () => number
}

/**
 * Ask for the microphone and start recording. The speech service takes at most 30 s per call, so
 * the recorder is restarted every `segmentSeconds` on the same microphone stream: every piece is a
 * complete file of the phone's own format, and the server transcribes the pieces and joins the
 * text. Stops by itself after `maxSeconds`.
 */
export async function startRecording(
  maxSeconds: number,
  accepted: readonly string[],
  segmentSeconds = 28,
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
  const pieces: Blob[] = []
  let recorder: MediaRecorder
  let finishing = false
  let cancelled = false
  let startedAt = 0
  let segmentTimer: ReturnType<typeof setTimeout> | undefined
  const meter = loudness(stream)
  const release = () => {
    stream.getTracks().forEach((track) => track.stop())
    meter.close()
  }
  let settle!: { resolve: (b: Blob[]) => void; reject: (e: RecorderError) => void }
  const done = new Promise<Blob[]>((resolve, reject) => {
    settle = { resolve, reject }
  })

  const finish = () => {
    release()
    const total = pieces.reduce((n, piece) => n + piece.size, 0)
    if (cancelled || performance.now() - startedAt < MIN_MS || total === 0) {
      settle.reject(new RecorderError('too_short'))
      return
    }
    settle.resolve(pieces.filter((piece) => piece.size > 0))
  }

  const startPiece = () => {
    const chunks: Blob[] = []
    recorder = new MediaRecorder(stream, { mimeType: type })
    recorder.ondataavailable = (e) => {
      if (e.data.size > 0) chunks.push(e.data)
    }
    recorder.onstop = () => {
      pieces.push(new Blob(chunks, { type: baseType(recorder.mimeType || type) }))
      if (finishing) finish()
      else startPiece() // the piece hit segmentSeconds: keep listening in a new file
    }
    recorder.onerror = () => {
      clearTimeout(segmentTimer)
      release()
      settle.reject(new RecorderError('unsupported'))
    }
    recorder.start()
    segmentTimer = setTimeout(
      () => recorder.state === 'recording' && recorder.stop(),
      segmentSeconds * 1000,
    )
  }

  const end = (cancel: boolean) => {
    cancelled = cancelled || cancel
    finishing = true
    clearTimeout(totalTimer)
    clearTimeout(segmentTimer)
    if (recorder.state === 'recording') recorder.stop()
    else finish()
  }
  const totalTimer = setTimeout(() => end(false), maxSeconds * 1000)
  startPiece()
  startedAt = performance.now()
  return {
    done,
    stop: () => end(false),
    cancel: () => end(true),
    level: meter.level,
  }
}

/** Live loudness (RMS of the waveform) of the microphone, read on demand; nothing is recorded by it. */
function loudness(stream: MediaStream): { level: () => number; close: () => void } {
  const Ctx = typeof window !== 'undefined' ? window.AudioContext : undefined
  if (!Ctx) return { level: () => 0, close: () => undefined }
  try {
    const ctx = new Ctx()
    const analyser = ctx.createAnalyser()
    analyser.fftSize = 512
    ctx.createMediaStreamSource(stream).connect(analyser)
    const wave = new Uint8Array(analyser.fftSize)
    return {
      level: () => {
        analyser.getByteTimeDomainData(wave)
        let sum = 0
        for (const v of wave) sum += ((v - 128) / 128) ** 2
        return Math.min(1, Math.sqrt(sum / wave.length) * 5)
      },
      close: () => void ctx.close().catch(() => undefined),
    }
  } catch {
    return { level: () => 0, close: () => undefined }
  }
}
