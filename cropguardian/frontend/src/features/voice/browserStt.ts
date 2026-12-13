/**
 * Fallback speech-to-text on the phone itself (Chrome's SpeechRecognition, bn-BD). Used only when
 * the server has no STT (VOICE_MODE=text_only). The browser vendor processes the audio, so this
 * needs the same voice consent as server STT (DECISIONS D-046); the text is sent as stt=browser.
 */
interface RecognitionResult {
  0: { transcript: string }
  isFinal: boolean
}
interface RecognitionEvent {
  results: ArrayLike<RecognitionResult>
}
interface Recognition {
  lang: string
  interimResults: boolean
  continuous: boolean
  maxAlternatives: number
  onresult: ((e: RecognitionEvent) => void) | null
  onerror: ((e: { error: string }) => void) | null
  onend: (() => void) | null
  start: () => void
  stop: () => void
}
type RecognitionCtor = new () => Recognition

function ctor(): RecognitionCtor | undefined {
  if (typeof window === 'undefined') return undefined
  const w = window as unknown as {
    SpeechRecognition?: RecognitionCtor
    webkitSpeechRecognition?: RecognitionCtor
  }
  return w.SpeechRecognition ?? w.webkitSpeechRecognition
}

export function browserSttSupported(): boolean {
  return !!ctor()
}

export interface Listening {
  done: Promise<string>
  stop: () => void
}

/** Listen once in Bangla. Resolves with the final text ("" if nothing was understood). */
export function listenOnce(lang = 'bn-BD'): Listening {
  const Ctor = ctor()
  if (!Ctor) return { done: Promise.reject(new Error('unsupported')), stop: () => undefined }
  const rec = new Ctor()
  rec.lang = lang
  rec.interimResults = false
  rec.continuous = false
  rec.maxAlternatives = 1
  let text = ''
  const done = new Promise<string>((resolve, reject) => {
    rec.onresult = (e) => {
      text = Array.from(e.results)
        .filter((r) => r.isFinal)
        .map((r) => r[0].transcript)
        .join(' ')
        .trim()
    }
    rec.onerror = (e) => reject(new Error(e.error === 'not-allowed' ? 'denied' : e.error))
    rec.onend = () => resolve(text)
  })
  rec.start()
  return { done, stop: () => rec.stop() }
}
