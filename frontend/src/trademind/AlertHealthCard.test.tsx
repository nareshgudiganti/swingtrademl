import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import adminSource from './pages/AdminHome.tsx?raw'
import cardSource from './AlertHealthCard.tsx?raw'
import { AlertHealthCardView } from './AlertHealthCard'

const NOW = new Date('2026-12-08T11:00:00+00:00')

describe('AlertHealthCardView', () => {
  it('shows the last good send and an empty history in plain words', () => {
    const html = renderToStaticMarkup(
      <AlertHealthCardView data={{ needs_attention: [], recent: [], last_success_at: '2026-12-08T10:30:00+00:00' }} now={NOW} />,
    )
    expect(html).toContain('data-testid="admin-telegram"')
    expect(html).toContain('Last message that got through')
    expect(html).toContain('8 Dec, 4:00 pm IST (30 minutes ago)')
    expect(html).toContain('No Telegram message failed in the last 24 hours.')
    expect(html).not.toContain('data-testid="email-failed"')
  })

  it('lists a failed routine message by its kind, as not delivered, without raising it as urgent', () => {
    const html = renderToStaticMarkup(
      <AlertHealthCardView
        data={{
          needs_attention: [],
          last_success_at: null,
          email_failed_24h: 0,
          recent: [
            {
              id: 'i1',
              state: 'info_failed',
              event: 'daily_summary',
              status: 429,
              attempts: 1,
              first_failed_at: '2026-12-08T10:00:00+00:00',
              last_attempt_at: '2026-12-08T10:00:00+00:00',
              retry_lost: false,
            },
          ],
        }}
        now={NOW}
      />,
    )
    expect(html).toContain('The daily summary')
    expect(html).toContain('Not delivered (routine message)')
    expect(html).toContain('Too many messages (429)')
    expect(html).not.toContain('data-testid="email-failed"')
  })

  it('shows how many emails could not be sent in the last day, only when there were some', () => {
    const data = { needs_attention: [], recent: [], last_success_at: null }
    const some = renderToStaticMarkup(<AlertHealthCardView data={{ ...data, email_failed_24h: 2 }} now={NOW} />)
    expect(some).toContain('data-testid="email-failed"')
    expect(some).toContain('Emails not sent in the last 24 hours')
    expect(some).toMatch(/data-testid="email-failed"[^>]*>2</)
    expect(some).toContain('No Telegram message failed in the last 24 hours.')
    expect(some).not.toContain('tried once')
    expect(renderToStaticMarkup(<AlertHealthCardView data={{ ...data, email_failed_24h: 0 }} now={NOW} />)).not.toContain(
      'email-failed',
    )
  })

  it('says not recorded yet, and lists each failure without any message text', () => {
    const html = renderToStaticMarkup(
      <AlertHealthCardView
        data={{
          needs_attention: [],
          last_success_at: null,
          recent: [
            {
              id: 'x1',
              state: 'gave_up',
              event: 'order',
              status: 503,
              attempts: 3,
              first_failed_at: '2026-12-08T10:00:00+00:00',
              last_attempt_at: '2026-12-08T10:06:00+00:00',
              retry_lost: false,
            },
          ],
        }}
        now={NOW}
      />,
    )
    expect(html).toContain('Not recorded yet')
    expect(html).toContain('An order')
    expect(html).toContain('Gave up after 3 tries')
    expect(html).toContain('Telegram busy or down (503)')
    expect(html).toContain('8 Dec, 3:36 pm IST')
  })

  it('says it could not read the record when the read failed', () => {
    const html = renderToStaticMarkup(<AlertHealthCardView data={undefined} failed now={NOW} />)
    expect(html).toContain('Could not read the Telegram record right now.')
  })
})

describe('wiring', () => {
  it('sits on the owner-only Admin page and only reads', () => {
    expect(adminSource).toContain('<AlertHealthCard />')
    expect(cardSource).toContain('api.adminAlertHealth')
    expect(cardSource).not.toMatch(/\bpost\(|\bput\(|\bdel\(|useMutation/)
  })
})
