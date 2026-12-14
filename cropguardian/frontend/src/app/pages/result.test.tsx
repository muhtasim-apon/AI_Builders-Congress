import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { describe, expect, it } from 'vitest'
import { problem, server, signedIn } from '../../../tests/msw'
import { bnText, renderApp } from '../../../tests/render'

const ID = '9cc2a6f8-b4c3-4e9b-b68d-f4bff84e7341'
const READY = { timeout: 10_000 }

function scan(overrides: Record<string, unknown> = {}) {
  return {
    id: ID,
    created_at: '2026-12-14T07:32:00Z',
    status: 'diagnosed',
    crop: 'rice',
    disease: 'brown_spot',
    disease_bn: 'বাদামি দাগ রোগ',
    disease_en: 'Brown spot',
    confidence_band: 'high',
    reason: null,
    region_code: 'BD-C',
    advice: {
      summary_bn: 'সারাংশ',
      steps_bn: ['সুষম সারের ব্যবহার।'],
      safety_bn: 'নিরাপত্তা',
      citations: ['bs-1'],
    },
    advice_source: 'static_card',
    citations: [],
    model: null,
    prompt_version: null,
    latency_ms: null,
    kb_version: 'kb',
    reviewed_by_agronomist: false,
    synthetic: false,
    my_feedback: null,
    ...overrides,
  }
}

function serve(body: ReturnType<typeof scan>, onPost?: (b: unknown) => Response) {
  const posts: unknown[] = []
  server.use(
    http.get('*/api/v1/auth/state', () => HttpResponse.json(signedIn('FARMER', 'app'))),
    http.get(`*/api/v1/scans/${ID}`, () => HttpResponse.json(body)),
    http.post(`*/api/v1/scans/${ID}/feedback`, async ({ request }) => {
      const b = await request.json()
      posts.push(b)
      return onPost ? onPost(b) : HttpResponse.json({ target: 'scan', id: ID, helpful: true })
    }),
  )
  return posts
}

describe('result page: was this advice useful?', { timeout: 20_000 }, () => {
  it('asks once, saves the answer and thanks the farmer', async () => {
    const posts = serve(scan())
    const user = userEvent.setup()
    renderApp(`/app/scan/${ID}`)
    expect(await screen.findByText(bnText('result.feedback.question'), {}, READY)).toBeVisible()
    await user.click(screen.getByRole('button', { name: bnText('result.feedback.notHelpful') }))
    expect(await screen.findByText(bnText('result.feedback.thanks'))).toBeVisible()
    expect(posts).toEqual([{ helpful: false }])
    expect(screen.queryByText(bnText('result.feedback.question'))).toBeNull()
  })

  it('does not ask again when the farmer already answered', async () => {
    serve(scan({ my_feedback: true }))
    renderApp(`/app/scan/${ID}`)
    expect(await screen.findByText(bnText('result.feedback.thanks'), {}, READY)).toBeVisible()
    expect(screen.queryByRole('button', { name: bnText('result.feedback.helpful') })).toBeNull()
  })

  it('is not shown when there was no advice to rate', async () => {
    serve(
      scan({
        status: 'not_sure',
        disease: null,
        advice: null,
        advice_source: 'none',
        reason: 'poor_image',
      }),
    )
    renderApp(`/app/scan/${ID}`)
    await screen.findByText(bnText('cg.result.scanAgain'), {}, READY)
    expect(screen.queryByText(bnText('result.feedback.question'))).toBeNull()
  })

  it('keeps the question and shows an error when saving fails', async () => {
    serve(scan(), () => problem(503, 'service_unavailable'))
    const user = userEvent.setup()
    renderApp(`/app/scan/${ID}`)
    await user.click(
      await screen.findByRole('button', { name: bnText('result.feedback.helpful') }, READY),
    )
    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent(bnText('errors.generic')),
    )
    expect(screen.getByRole('button', { name: bnText('result.feedback.helpful') })).toBeEnabled()
  })
})
