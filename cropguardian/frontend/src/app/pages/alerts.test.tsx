import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { describe, expect, it } from 'vitest'
import { server, signedIn } from '../../../tests/msw'
import { renderApp } from '../../../tests/render'

const ALERT = {
  id: 'a1',
  disease: 'brown_spot',
  disease_bn: 'বাদামি দাগ রোগ',
  disease_en: 'Brown spot',
  region_code: 'BD-C',
  region_bn: 'ঢাকা',
  region_en: 'Dhaka',
  case_count: 5,
  window_start: '2026-12-08T00:00:00Z',
  window_end: '2026-12-14T00:00:00Z',
  status: 'approved',
  decided_at: '2026-12-14T01:00:00Z',
  created_at: '2026-12-14T00:30:00Z',
  unverified: true,
  synthetic: true,
  risk_band: 'high',
}

function alertsServer(notifications: { id: string; read: boolean }[]) {
  const read: string[] = []
  const items = () =>
    notifications.map((n) => ({
      id: n.id,
      kind: 'outbreak_alert',
      payload: { alert_id: 'a1' },
      link: '/app/alerts',
      read: n.read || read.includes(n.id),
      created_at: '2026-12-14T01:00:00Z',
    }))
  server.use(
    http.get('*/api/v1/auth/state', () => HttpResponse.json(signedIn('FARMER', 'app'))),
    http.get('*/api/v1/alerts', () => HttpResponse.json({ alerts: [ALERT] })),
    http.get('*/api/v1/me/notifications', () =>
      HttpResponse.json({ notifications: items(), unread: items().filter((n) => !n.read).length }),
    ),
    http.post('*/api/v1/me/notifications/:id/read', ({ params }) => {
      read.push(String(params.id))
      return new HttpResponse(null, { status: 204 })
    }),
  )
  return read
}

describe('alerts page (D-055)', () => {
  it('shows unread approved-alert notifications and marks them read', async () => {
    const read = alertsServer([
      { id: 'n1', read: false },
      { id: 'n2', read: false },
      { id: 'n3', read: true },
    ])
    renderApp('/app/alerts')
    await screen.findByText('বাদামি দাগ রোগ', undefined, { timeout: 5000 })
    expect(
      await screen.findByText('আপনার বিভাগের জন্য ২টি নতুন সতর্কতা এসেছে।'),
    ).toBeInTheDocument()
    expect(screen.getByText('আবহাওয়াজনিত ঝুঁকি: বেশি')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'পড়া হয়েছে' }))
    await waitFor(() => expect(read).toEqual(['n1', 'n2']))
    await waitFor(() =>
      expect(screen.queryByText('আপনার বিভাগের জন্য ২টি নতুন সতর্কতা এসেছে।')).toBeNull(),
    )
  })

  it('shows no notice when everything is read and no band when it is unknown', async () => {
    alertsServer([{ id: 'n1', read: true }])
    server.use(
      http.get('*/api/v1/alerts', () =>
        HttpResponse.json({ alerts: [{ ...ALERT, risk_band: 'unknown' }] }),
      ),
    )
    renderApp('/app/alerts')
    expect(
      await screen.findByText('বাদামি দাগ রোগ', undefined, { timeout: 5000 }),
    ).toBeInTheDocument()
    expect(screen.queryByText(/নতুন সতর্কতা এসেছে/)).toBeNull()
    expect(screen.queryByText(/আবহাওয়াজনিত ঝুঁকি/)).toBeNull()
  })
})
