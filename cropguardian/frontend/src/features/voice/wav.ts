/**
 * 16 kHz mono 16-bit PCM WAV: the only audio format the server accepts (DECISIONS D-043). The
 * phone records in whatever MediaRecorder supports, decodes it and resamples to this before upload.
 */
export const WAV_RATE = 16_000

/** Encode mono float samples (-1..1) as a PCM16 WAV file. Out-of-range samples are clipped. */
export function encodeWav(samples: Float32Array, rate = WAV_RATE): Blob {
  const buffer = new ArrayBuffer(44 + samples.length * 2)
  const view = new DataView(buffer)
  const ascii = (offset: number, text: string) => {
    for (let i = 0; i < text.length; i += 1) view.setUint8(offset + i, text.charCodeAt(i))
  }
  ascii(0, 'RIFF')
  view.setUint32(4, 36 + samples.length * 2, true)
  ascii(8, 'WAVE')
  ascii(12, 'fmt ')
  view.setUint32(16, 16, true) // fmt chunk size
  view.setUint16(20, 1, true) // PCM
  view.setUint16(22, 1, true) // mono
  view.setUint32(24, rate, true)
  view.setUint32(28, rate * 2, true) // byte rate
  view.setUint16(32, 2, true) // block align
  view.setUint16(34, 16, true) // bits per sample
  ascii(36, 'data')
  view.setUint32(40, samples.length * 2, true)
  samples.forEach((value, i) => {
    const s = Math.max(-1, Math.min(1, value))
    view.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true)
  })
  return new Blob([buffer], { type: 'audio/wav' })
}

/** Seconds of audio in a WAV produced by `encodeWav`. */
export function wavSeconds(bytes: number, rate = WAV_RATE): number {
  return Math.max(0, bytes - 44) / (rate * 2)
}
