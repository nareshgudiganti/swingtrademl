import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'

import type { IngestStatus } from '../jobs'
import Jobs, { IngestCard } from './Jobs'

vi.mock('../../api/client', () => ({
  api: { adminJobs: vi.fn(), adminIngest: vi.fn() },
}))

const LOGIN = { reason_text: 'the Zerodha login has expired', next_step: 'Log in to Kite. The next retry downloads the missing prices.' }
const LATE = { reason_text: "Zerodha has not published this day's price yet", next_step: 'Nothing to do; the next retry checks again.' }

const base: IngestStatus = {
  available: true,
  target_session: '2026-11-13',
  last_run_at: '2026-11-13T10:40:00Z', // 16:10 IST
  trigger: 'retry',
  attempts: 2,
  eligible_count: 52,
  fetched: 52,
  current: 0,
  missing_count: 0,
  missing: [],
  last_full_success_at: '2026-11-12T10:12:00Z', // 15:42 IST
  alert_sent_at: null,
  all_in: true,
  current_session: '2026-11-13',
  is_current: true,
}

const missing: IngestStatus = {
  ...base,
  fetched: 49,
  missing_count: 3,
  all_in: false,
  alert_sent_at: '2026-11-13T10:40:05Z',
  missing: [
    { symbol: 'ABC', reason: 'session_expired', ...LOGIN },
    { symbol: 'XYZ', reason: 'session_expired', ...LOGIN },
    { symbol: 'QRS', reason: 'not_published', ...LATE },
  ],
}

const none: IngestStatus = {
  ...base,
  available: false,
  target_session: null,
  last_run_at: null,
  trigger: null,
  attempts: null,
  eligible_count: null,
  fetched: null,
  current: null,
  last_full_success_at: null,
  all_in: false,
  is_current: false,
}

const render = (node: React.ReactNode, seed?: IngestStatus) => {
  const qc = new QueryClient()
  if (seed) qc.setQueryData(['admin-jobs-ingest'], seed)
  return renderToStaticMarkup(
    <QueryClientProvider client={qc}>
      <MemoryRouter>{node}</MemoryRouter>
    </QueryClientProvider>,
  )
}

const count = (html: string, text: string) => html.split(text).length - 1

describe("Admin > Jobs, today's prices", () => {
  it('all in: one line with the count and the IST check time', () => {
    const html = render(<IngestCard data={base} />)
    expect(html).toContain('All 52 stocks have today&#x27;s price (checked 13 Nov, 16:10)')
    expect(html).not.toContain('ingest-missing')
    expect(html).not.toContain('What to do')
  })

  it('missing: lists each stock with its reason, and each next step once per reason', () => {
    const html = render(<IngestCard data={missing} />)
    expect(html).toContain('3 of 52 stocks are missing today&#x27;s price')
    for (const s of ['ABC', 'XYZ', 'QRS']) expect(html).toContain(`data-symbol="${s}"`)
    expect(count(html, 'The Zerodha login has expired</td>')).toBe(2)
    expect(count(html, LOGIN.next_step)).toBe(1)
    expect(count(html, LATE.next_step)).toBe(1)
    expect(html).toContain('(2 stocks)')
    expect(html).toContain('(1 stock)')
    expect(html).toContain('Last time every price was in: 12 Nov, 15:42.')
    expect(html).toContain('Alert sent 13 Nov, 16:10.')
  })

  it('missing with no alert yet says so', () => {
    const html = render(<IngestCard data={{ ...missing, alert_sent_at: null }} />)
    expect(html).toContain('No alert sent yet.')
  })

  it('no record: says nothing has been recorded yet', () => {
    const html = render(<IngestCard data={none} />)
    expect(html).toContain('No price download recorded yet.')
    expect(html).not.toContain('ingest-missing')
  })

  it("an older day's record is not shown as today's", () => {
    const html = render(<IngestCard data={{ ...missing, current_session: '2026-11-16', is_current: false }} />)
    expect(html).toContain('No price download recorded yet for this trading day. The last one was for')
    expect(html).toContain('2026-11-13')
    expect(html).not.toContain('ingest-missing')
  })

  it('the Jobs page shows the card from the price-check query', () => {
    const html = render(<Jobs />, missing)
    expect(html).toContain('Today&#x27;s prices')
    expect(html).toContain('3 of 52 stocks are missing today&#x27;s price')
  })
})
