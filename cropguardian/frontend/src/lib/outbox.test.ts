import { describe, expect, it } from 'vitest'
import { clearOutboxes } from './outbox'

function store(keys: string[]) {
  const items = new Map(keys.map((k) => [k, { key: k }]))
  return {
    items,
    list: async () => [...items.values()],
    remove: async (key: string) => void items.delete(key),
  }
}

describe('clearOutboxes', () => {
  it('empties every queue so the next person on the phone cannot send them', async () => {
    const photos = store(['a', 'b'])
    const turns = store(['t1'])
    await clearOutboxes([photos, turns])
    expect(photos.items.size).toBe(0)
    expect(turns.items.size).toBe(0)
  })

  it('propagates a storage failure (the caller decides; sign-out ignores it)', async () => {
    const broken = {
      list: async () => {
        throw new Error('idb-open')
      },
      remove: async () => undefined,
    }
    await expect(clearOutboxes([broken])).rejects.toThrow('idb-open')
  })
})
