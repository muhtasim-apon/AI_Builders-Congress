/**
 * Offline outbox (Gantt P3 step 2): photos taken without a network wait in IndexedDB and are sent
 * when the device is back online, with the SAME Idempotency-Key, so a retry never makes a second
 * scan. State machine per item: queued -> sending -> (sent: removed) | (failed: back to queued).
 * Storage can be unavailable (private mode): every call fails soft and the UI says so.
 */

export interface OutboxItem {
  key: string // the Idempotency-Key, also the IndexedDB key
  region: string
  blob: Blob
  createdAt: number
}

/** A voice turn waiting for the network (plan.md P7). Audio and photo stay on the phone until it
 * is sent, then it is removed; "Delete all" in the conversation clears it too. */
export interface VoiceOutboxItem {
  key: string // the turn's Idempotency-Key
  /** Empty when the first question was asked offline: the conversation is created when sent. */
  conversationId: string
  region?: string
  scanId?: string
  audio?: Blob | Blob[]
  text?: string
  answerOptionId?: string
  image?: Blob
  createdAt: number
}

const MAX_ITEMS = 20

function makeStore<T extends { key: string; createdAt: number }>(
  dbName: string,
  storeName: string,
) {
  function open(): Promise<IDBDatabase> {
    return new Promise((resolve, reject) => {
      if (typeof indexedDB === 'undefined') {
        reject(new Error('no-indexeddb'))
        return
      }
      const req = indexedDB.open(dbName, 1)
      req.onupgradeneeded = () => req.result.createObjectStore(storeName, { keyPath: 'key' })
      req.onsuccess = () => resolve(req.result)
      req.onerror = () => reject(req.error ?? new Error('idb-open'))
    })
  }

  function tx<R>(
    mode: IDBTransactionMode,
    run: (store: IDBObjectStore) => IDBRequest<R>,
  ): Promise<R> {
    return open().then(
      (db) =>
        new Promise<R>((resolve, reject) => {
          const t = db.transaction(storeName, mode)
          const req = run(t.objectStore(storeName))
          req.onsuccess = () => resolve(req.result)
          req.onerror = () => reject(req.error ?? new Error('idb-request'))
          t.oncomplete = () => db.close()
        }),
    )
  }

  return {
    async list(): Promise<T[]> {
      try {
        const items = await tx<T[]>('readonly', (s) => s.getAll() as IDBRequest<T[]>)
        return items.sort((a, b) => a.createdAt - b.createdAt)
      } catch {
        return []
      }
    },
    async add(item: T): Promise<boolean> {
      try {
        if ((await this.list()).length >= MAX_ITEMS) return false
        await tx('readwrite', (s) => s.put(item))
        return true
      } catch {
        return false
      }
    },
    async remove(key: string): Promise<void> {
      try {
        await tx('readwrite', (s) => s.delete(key))
      } catch {
        // nothing to do: the next sync will try again and the server dedupes by key
      }
    },
  }
}

export const outbox = makeStore<OutboxItem>('cg-outbox', 'photos')
export const voiceOutbox = makeStore<VoiceOutboxItem>('cg-voice-outbox', 'turns')

type Clearable = { list(): Promise<{ key: string }[]>; remove(key: string): Promise<void> }

/** Sign-out empties both queues: items carry no owner, so on a shared phone the next person to sign
 * in would otherwise send the previous farmer's photos and voice under their own account. */
export async function clearOutboxes(
  stores: Clearable[] = [outbox, voiceOutbox] as unknown as Clearable[],
): Promise<void> {
  for (const store of stores) for (const item of await store.list()) await store.remove(item.key)
}

/** Send every queued item once. Returns how many were sent. Stops at the first network failure. */
export async function flushOutbox<T extends { key: string; createdAt: number } = OutboxItem>(
  send: (item: T) => Promise<unknown>,
  isNetworkError: (err: unknown) => boolean,
  store: { list(): Promise<T[]>; remove(key: string): Promise<void> } = outbox as unknown as {
    list(): Promise<T[]>
    remove(key: string): Promise<void>
  },
): Promise<number> {
  let sent = 0
  for (const item of await store.list()) {
    try {
      await send(item)
      await store.remove(item.key)
      sent += 1
    } catch (err) {
      if (isNetworkError(err)) break // still offline: keep the rest queued
      await store.remove(item.key) // server rejected it (bad file): retrying would never succeed
    }
  }
  return sent
}
