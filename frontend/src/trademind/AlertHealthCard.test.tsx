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
    expect(html).toContain('No urgent alert failed in the last 24 hours.')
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
