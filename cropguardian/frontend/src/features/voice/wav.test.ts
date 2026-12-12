import { describe, expect, it } from 'vitest'
import { encodeWav, wavSeconds, WAV_RATE } from './wav'

async function bytes(blob: Blob): Promise<DataView> {
  return new DataView(await blob.arrayBuffer())
}

const ascii = (v: DataView, at: number, n: number) =>
  String.fromCharCode(...Array.from({ length: n }, (_, i) => v.getUint8(at + i)))

describe('encodeWav', () => {
  it('writes the 16 kHz mono PCM16 header the server accepts', async () => {
    const v = await bytes(encodeWav(new Float32Array(WAV_RATE)))
    expect(ascii(v, 0, 4)).toBe('RIFF')
    expect(ascii(v, 8, 4)).toBe('WAVE')
    expect(ascii(v, 12, 4)).toBe('fmt ')
    expect(v.getUint16(20, true)).toBe(1) // PCM
    expect(v.getUint16(22, true)).toBe(1) // mono
    expect(v.getUint32(24, true)).toBe(16_000)
    expect(v.getUint16(34, true)).toBe(16) // bits
    expect(ascii(v, 36, 4)).toBe('data')
    expect(v.getUint32(40, true)).toBe(WAV_RATE * 2)
    expect(v.getUint32(4, true)).toBe(v.byteLength - 8)
  })

  it('clips out-of-range samples instead of wrapping', async () => {
    const v = await bytes(encodeWav(new Float32Array([2, -2, 0, 0.5])))
    expect(v.getInt16(44, true)).toBe(0x7fff)
    expect(v.getInt16(46, true)).toBe(-0x8000)
    expect(v.getInt16(48, true)).toBe(0)
    expect(v.getInt16(50, true)).toBe(Math.trunc(0.5 * 0x7fff))
  })

  it('is typed audio/wav and its length gives the duration back', () => {
    const blob = encodeWav(new Float32Array(WAV_RATE * 3))
    expect(blob.type).toBe('audio/wav')
    expect(wavSeconds(blob.size)).toBeCloseTo(3)
    expect(wavSeconds(10)).toBe(0) // never negative
  })

  it('an empty recording is still a valid (zero-length) file', async () => {
    const v = await bytes(encodeWav(new Float32Array(0)))
    expect(v.byteLength).toBe(44)
    expect(v.getUint32(40, true)).toBe(0)
  })
})
