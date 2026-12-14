/** Web Push for approved outbreak alerts (spec FR-OUT-4; DECISIONS D-057).
 * Opt-in only: nothing is registered until the farmer presses the button. In-app notifications
 * work without any of this; push is an extra for phones that support it. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../lib/api'

export const SW_URL = '/sw.js'

export interface VapidKey {
  enabled: boolean
  public_key: string | null
}

interface Consent {
  purpose: string
  granted: boolean
}

export const pushKeys = {
  vapid: ['push', 'vapid'] as const,
  consents: ['me', 'consents'] as const,
  subscribed: ['push', 'subscribed'] as const,
}

export function pushSupported(): boolean {
  return (
    typeof window !== 'undefined' &&
    'serviceWorker' in navigator &&
    'PushManager' in window &&
    'Notification' in window
  )
}

/** base64url (VAPID public key) -> bytes, as PushManager.subscribe expects. */
export function urlBase64ToUint8Array(value: string): Uint8Array<ArrayBuffer> {
  if (!/^[A-Za-z0-9_-]+={0,2}$/.test(value)) throw new Error('bad_key')
  const padded = value
    .replace(/-/g, '+')
    .replace(/_/g, '/')
    .padEnd(Math.ceil(value.length / 4) * 4, '=')
  const raw = atob(padded)
  return Uint8Array.from(raw, (ch) => ch.charCodeAt(0)) as Uint8Array<ArrayBuffer>
}

async function currentSubscription(): Promise<PushSubscription | null> {
  if (!pushSupported()) return null
  const reg = await navigator.serviceWorker.getRegistration('/')
  return reg ? reg.pushManager.getSubscription() : null
}

export function useVapidKey() {
  return useQuery({
    queryKey: pushKeys.vapid,
    queryFn: () => api.get<VapidKey>('/api/v1/push/vapid-key'),
    staleTime: 5 * 60_000,
  })
}

export function useAlertConsent() {
  return useQuery({
    queryKey: pushKeys.consents,
    queryFn: () =>
      api
        .get<{ consents: Consent[] }>('/api/v1/me/consents')
        .then((r) => r.consents.find((c) => c.purpose === 'push_alerts')?.granted === true),
  })
}

export function useSetAlertConsent() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (granted: boolean) =>
      api.put('/api/v1/me/consents', { purpose: 'push_alerts', granted }),
    onSuccess: () => client.invalidateQueries({ queryKey: pushKeys.consents }),
  })
}

export function usePushSubscribed() {
  return useQuery({
    queryKey: pushKeys.subscribed,
    queryFn: async () => (await currentSubscription()) !== null,
    enabled: pushSupported(),
  })
}

export class PushDeniedError extends Error {}

export function useTogglePush() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async ({ on, publicKey }: { on: boolean; publicKey: string | null }) => {
      if (!on) {
        const sub = await currentSubscription()
        if (sub) {
          // server first: if that fails the browser keeps the subscription and can try again
          await api.post('/api/v1/push/unsubscribe', { endpoint: sub.endpoint })
          await sub.unsubscribe()
        }
        return
      }
      if (!publicKey) throw new PushDeniedError('disabled')
      const permission = await Notification.requestPermission()
      if (permission !== 'granted') throw new PushDeniedError(permission)
      const reg = await navigator.serviceWorker.register(SW_URL, { scope: '/' })
      await navigator.serviceWorker.ready
      const sub =
        (await reg.pushManager.getSubscription()) ??
        (await reg.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: urlBase64ToUint8Array(publicKey),
        }))
      const json = sub.toJSON()
      try {
        await api.post('/api/v1/push/subscribe', {
          endpoint: sub.endpoint,
          keys: { p256dh: json.keys?.p256dh ?? '', auth: json.keys?.auth ?? '' },
        })
      } catch (error) {
        await sub.unsubscribe() // the server refused it: do not leave a dangling subscription
        throw error
      }
    },
    onSettled: () => client.invalidateQueries({ queryKey: pushKeys.subscribed }),
  })
}

/** Called on logout: this browser stops receiving this account's alerts. Best effort. */
export async function dropPushOnLogout(): Promise<void> {
  try {
    const sub = await currentSubscription()
    if (!sub) return
    await api.post('/api/v1/push/unsubscribe', { endpoint: sub.endpoint }).catch(() => undefined)
    await sub.unsubscribe()
  } catch {
    // never block logout on push clean-up
  }
}
