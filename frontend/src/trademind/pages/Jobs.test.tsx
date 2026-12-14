import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'

import type { IngestStatus, ScanSummary } from '../jobs'
import Jobs, { IngestCard, ScanCard } from './Jobs'

vi.mock('../../api/client', () => ({
  api: { adminJobs: vi.fn(), adminIngest: vi.fn(), adminScanSummary: vi.fn() },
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

const scan: ScanSummary = {
  available: true,
  today: '2026-12-14',
  current_session: '2026-12-14',
  is_current: true,
  runs_available: true,
  scheduled: { ran_today: true, started_at: '2026-12-14T10:15:00+00:00', status: 'ok', error_kind: null }, // 15:45 IST
  target_session: '2026-12-14',
  status: 'complete',
  produced_by: 'scheduled',
  attempts: 1,
  last_run_at: '2026-12-14T15:46:00+05:30',
  prices_ready: true,
  waiting_reason: null,
  required_count: 220,
  arrived_count: 220,
  instruments_evaluated: 214,
  skipped_stale_count: 6,
  skipped_stale: ['AAA', 'BBB'],
  errors: 0,
  signals_generated: 3,
}

describe("Admin > Jobs, today's scan", () => {
  it('scheduled run finished: says so, with counts', () => {
    const html = render(<ScanCard data={scan} />)
    expect(html).toContain('Scheduled 15:45 scan: ran at 15:45, finished the scan.')
    expect(html).toContain('done by the scheduled 15:45 run at 14 Dec, 15:46 using 14 Dec prices')
    expect(html).toContain('checked 214 · skipped 6 (old prices) · 0 errors')
    expect(html).toContain('AAA, BBB')
  })

  it('scheduled waited, a retry finished it: both are told apart', () => {
    const html = render(
      <ScanCard data={{ ...scan, produced_by: 'retry', attempts: 3, last_run_at: '2026-12-14T16:20:00+05:30', errors: 1 }} />,
    )
    expect(html).toContain('ran at 15:45. The scan itself was carried out by a retry (3rd try).')
    expect(html).toContain('done by a retry (3rd try) at 14 Dec, 16:20 using 14 Dec prices')
    expect(html).toContain('1 error')
    expect(html).not.toContain('1 errors')
  })

  it('a retry on the first try makes no claim about what the scheduled run did', () => {
    const html = render(<ScanCard data={{ ...scan, produced_by: 'retry', attempts: 1 }} />)
    expect(html).toContain('ran at 15:45. The scan itself was carried out by a retry (1st try).')
    expect(html).not.toContain('waited')
    expect(html).not.toContain('already done')
  })

  it('manual run with no scheduled run today', () => {
    const html = render(
      <ScanCard data={{ ...scan, produced_by: 'manual', scheduled: { ...scan.scheduled, ran_today: false, started_at: null, status: null } }} />,
    )
    expect(html).toContain('Scheduled 15:45 scan: has not run today.')
    expect(html).toContain('done by a manual run at 14 Dec, 15:46')
  })

  it('gave up shows the recorded reason', () => {
    const html = render(
      <ScanCard data={{ ...scan, status: 'gave_up', waiting_reason: '12 of 220 stocks have no price', produced_by: 'retry', attempts: 5 }} />,
    )
    expect(html).toContain('Gave up: no scan for 14 Dec (12 of 220 stocks have no price). Last tried by a retry (5th try) at 14 Dec, 15:46')
  })

  it("an older day's record is not shown as today's", () => {
    const html = render(<ScanCard data={{ ...scan, target_session: '2026-12-11', is_current: false }} />)
    expect(html).toContain('No scan recorded yet for 14 Dec. The last record is from 11 Dec.')
    expect(html).toContain('No result recorded for this trading day yet.')
    expect(html).not.toContain('checked 214')
    expect(html).not.toContain('scan-skipped')
  })

  it('no record at all', () => {
    const html = render(
      <ScanCard data={{ ...scan, available: false, status: null, is_current: false, scheduled: { ...scan.scheduled, ran_today: false } }} />,
    )
    expect(html).toContain('No scan has been recorded yet.')
  })

  it('a failed scheduled job names the kind of problem, not an error message', () => {
    const html = render(
      <ScanCard data={{ ...scan, scheduled: { ...scan.scheduled, status: 'failed', error_kind: 'OperationalError' } }} />,
    )
    expect(html).toContain('ran at 15:45 but failed (database problem).')
  })

  it('a long skipped list shows ten names and the rest as a count', () => {
    const names = Array.from({ length: 50 }, (_, i) => `S${i}`)
    const html = render(<ScanCard data={{ ...scan, skipped_stale: names, skipped_stale_count: 80 }} />)
    expect(html).toContain('S9')
    expect(html).not.toContain('S10,')
    expect(html).toContain('and 70 more')
  })

  it('the Jobs page shows the scan card from its query', () => {
    const qc = new QueryClient()
    qc.setQueryData(['admin-jobs-scan'], scan)
    const html = renderToStaticMarkup(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <Jobs />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    expect(html).toContain("Today&#x27;s scan")
    expect(html).toContain('scan-final')
  })
})
