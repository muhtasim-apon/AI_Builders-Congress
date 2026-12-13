/**
 * Two short, soft sine tones (our own, synthesised with Web Audio: no audio file): rising when the
 * microphone is ready, falling when the answer to a spoken question has arrived.
 */
let ctx: AudioContext | undefined

/** Call inside the tap that starts recording, so the browser allows sound later. */
export function primeChime(): void {
  try {
    if (typeof window === 'undefined' || !window.AudioContext) return
    ctx ??= new window.AudioContext()
    void ctx.resume().catch(() => undefined)
  } catch {
    ctx = undefined
  }
}

const RISING = [659.25, 880]
const FALLING = [880, 659.25]

export function chime(kind: 'ready' | 'done'): void {
  const audio = ctx
  if (!audio || audio.state !== 'running') return
  const start = audio.currentTime
  ;(kind === 'ready' ? RISING : FALLING).forEach((freq, i) => {
    const osc = audio.createOscillator()
    const gain = audio.createGain()
    const at = start + i * 0.09
    osc.type = 'sine'
    osc.frequency.value = freq
    gain.gain.setValueAtTime(0, at)
    gain.gain.linearRampToValueAtTime(0.05, at + 0.015)
    gain.gain.exponentialRampToValueAtTime(0.0001, at + 0.22)
    osc.connect(gain).connect(audio.destination)
    osc.start(at)
    osc.stop(at + 0.25)
  })
}
