import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { server, signedIn } from '../../../tests/msw'
import { renderApp } from '../../../tests/render'
import { pushSupported, urlBase64ToUint8Array } from './push'

function farmerServer({ consent, vapid }: { consent: boolean; vapid: boolean }) {
  const puts: unknown[] = []
  const subscribed: unknown[] = []
  let granted = consent
  server.use(
    http.get('*/api/v1/auth/state', () => HttpResponse.json(signedIn('FARMER', 'app'))),
    http.get('*/api/v1/alerts', () => HttpResponse.json({ alerts: [] })),
    http.get('*/api/v1/me/notifications', () =>
      HttpResponse.json({ notifications: [], unread: 0 }),
    ),
    http.get('*/api/v1/me/consents', () =>
      HttpResponse.json({ consents: [{ purpose: 'push_alerts', granted }] }),
    ),
    http.put('*/api/v1/me/consents', async ({ request }) => {
      const body = (await request.json()) as { granted: boolean }
      puts.push(body)
      granted = body.granted
      return HttpResponse.json({ consents: [] })
    }),
    http.get('*/api/v1/push/vapid-key', () =>
      HttpResponse.json(
        vapid ? { enabled: true, public_key: 'BAQIDBA' } : { enabled: false, public_key: null },
      ),
    ),
    http.post('*/api/v1/push/subscribe', async ({ request }) => {
      subscribed.push(await request.json())
      return new HttpResponse(null, { status: 204 })
    }),
  )
  return { puts, subscribed }
}

function fakeBrowserPush(permission: NotificationPermission) {
  const sub = {
    endpoint: 'https://fcm.googleapis.com/fcm/send/t1',
    toJSON: () => ({ keys: { p256dh: 'BBBB', auth: 'AAAA' } }),
    unsubscribe: vi.fn(async () => true),
  }
  let current: typeof sub | null = null
  const reg = {
    pushManager: {
      getSubscription: vi.fn(async () => current),
      subscribe: vi.fn(async () => (current = sub)),
    },
  }
  vi.stubGlobal('PushManager', function PushManager() {})
  vi.stubGlobal('Notification', { requestPermission: vi.fn(async () => permission) })
  Object.defineProperty(navigator, 'serviceWorker', {
    configurable: true,
    value: {
      register: vi.fn(async () => reg),
      getRegistration: vi.fn(async () => (current ? reg : undefined)),
      ready: Promise.resolve(reg),
    },
  })
  return { reg, sub }
}

afterEach(() => {
  vi.unstubAllGlobals()
  Reflect.deleteProperty(navigator, 'serviceWorker')
})

describe('push helpers (D-057)', () => {
  it('decodes a base64url VAPID key and refuses anything else', () => {
    expect(Array.from(urlBase64ToUint8Array('AQID'))).toEqual([1, 2, 3])
    expect(Array.from(urlBase64ToUint8Array('_-8'))).toEqual([255, 239])
    expect(() => urlBase64ToUint8Array('<script>')).toThrow('bad_key')
    expect(() => urlBase64ToUint8Array('')).toThrow('bad_key')
  })

  it('reports no push support in a browser without the APIs', () => {
    expect(pushSupported()).toBe(false)
  })
})

describe('alert settings card (D-055/D-057)', () => {
  it('turns the alert consent on; no phone switch when the server has push off', async () => {
    const { puts } = farmerServer({ consent: false, vapid: false })
    renderApp('/app/alerts')
    const consent = await screen.findByRole(
      'switch',
      { name: /আমার বিভাগের সতর্কতা/ },
      { timeout: 5000 },
    )
    expect(consent).toHaveAttribute('aria-checked', 'false')
    await userEvent.click(consent)
    await waitFor(() => expect(puts).toEqual([{ purpose: 'push_alerts', granted: true }]))
    expect(
      await screen.findByText('এই ফোনে বা এখন নোটিফিকেশন চালু নেই; সতর্কতা অ্যাপের ভেতরে দেখাবে।'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('switch', { name: /ফোনে নোটিফিকেশন/ })).toBeNull()
  })

  it('subscribes this phone when permission is given', async () => {
    const { subscribed } = farmerServer({ consent: true, vapid: true })
    const { reg } = fakeBrowserPush('granted')
    renderApp('/app/alerts')
    const phone = await screen.findByRole('switch', { name: /ফোনে নোটিফিকেশন/ }, { timeout: 5000 })
    await userEvent.click(phone)
    await waitFor(() =>
      expect(subscribed).toEqual([
        {
          endpoint: 'https://fcm.googleapis.com/fcm/send/t1',
          keys: { p256dh: 'BBBB', auth: 'AAAA' },
        },
      ]),
    )
    expect(reg.pushManager.subscribe).toHaveBeenCalledWith(
      expect.objectContaining({ userVisibleOnly: true }),
    )
    await waitFor(() => expect(phone).toHaveAttribute('aria-checked', 'true'))
  })

  it('explains a blocked permission and sends nothing', async () => {
    const { subscribed } = farmerServer({ consent: true, vapid: true })
    const { reg } = fakeBrowserPush('denied')
    renderApp('/app/alerts')
    await userEvent.click(
      await screen.findByRole('switch', { name: /ফোনে নোটিফিকেশন/ }, { timeout: 5000 }),
    )
    expect(await screen.findByText(/নোটিফিকেশন বন্ধ আছে/)).toBeInTheDocument()
    expect(reg.pushManager.subscribe).not.toHaveBeenCalled()
    expect(subscribed).toEqual([])
  })
})
