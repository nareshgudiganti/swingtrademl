import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'

import type { IngestStatus, ScanStatus } from '../jobs'
import Jobs, { IngestCard, ScanCard } from './Jobs'

vi.mock('../../api/client', () => ({
  api: { adminJobs: vi.fn(), adminIngest: vi.fn(), adminScan: vi.fn() },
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

const render = (node: React.ReactNode, seed?: IngestStatus, scanSeed?: ScanStatus) => {
  const qc = new QueryClient()
  if (seed) qc.setQueryData(['admin-jobs-ingest'], seed)
  if (scanSeed) qc.setQueryData(['admin-jobs-scan'], scanSeed)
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

// ---------------------------------------------------------------- the 15:45 scheduled scan --

const ranToday: ScanStatus = {
  current_session: '2026-12-14',
  runs_available: true,
  scheduled: {
    last_started_at: '2026-12-14T10:15:00+00:00', // 15:45 IST
    last_finished_at: '2026-12-14T10:17:10+00:00',
    last_status: 'ok',
    last_error_kind: null,
    last_missed_at: null,
    running_since: null,
    ran_for_session: true,
    missed_for_session: false,
  },
  latest: {
    target_session: '2026-12-14',
    is_current: true,
    trigger: 'scheduled',
    status: 'complete',
    recorded_at: '2026-12-14T15:47:10+05:30',
    attempts: 1,
    prices_ready: true,
    required_count: 52,
    arrived_count: 52,
    missing_count: 0,
    stocks_checked: 104,
    signals_generated: 3,
    skipped_stale_count: 1,
    error_count: 0,
    reason: null,
  },
  latest_run: null,
}

describe('Admin > Jobs, 15:45 scheduled scan', () => {
  it("today's scheduled run: status, time, trading day, prices and counts", () => {
    const html = render(<ScanCard data={ranToday} />)
    expect(html).toContain('15:45 scheduled scan')
    expect(html).toContain('Trading day 2026-12-14')
    expect(html).toContain('>Ran<')
    expect(html).toContain('started 14 Dec, 15:45')
    expect(html).toContain('>Done<')
    expect(html).toContain('the 15:45 scheduled run')
    expect(html).toContain('52 of 52 stocks had the day&#x27;s price')
    expect(html).toContain('Stocks checked: 104')
    expect(html).toContain('Skipped, price too old: 1')
    expect(html).toContain('Errors: 0')
    expect(html).not.toContain('scan-latest-run')
  })

  it("yesterday's result is not shown as today's", () => {
    const data: ScanStatus = {
      ...ranToday,
      scheduled: { ...ranToday.scheduled, last_started_at: '2026-12-11T10:15:00+00:00', ran_for_session: false },
      latest: { ...ranToday.latest!, target_session: '2026-12-11', is_current: false },
    }
    const html = render(<ScanCard data={data} />)
    expect(html).toContain('Not run yet')
    expect(html).toContain('last ran 11 Dec, 15:45')
    expect(html).toContain('No scan result yet for this trading day. The last one was for 2026-12-11.')
    expect(html).not.toContain('Stocks checked')
  })

  it('a missed 15:45 run followed by a successful retry is shown separately', () => {
    const data: ScanStatus = {
      ...ranToday,
      scheduled: {
        ...ranToday.scheduled,
        last_started_at: '2026-12-11T10:15:00+00:00',
        last_missed_at: '2026-12-14T10:15:00+00:00',
        ran_for_session: false,
        missed_for_session: true,
      },
      latest: { ...ranToday.latest!, trigger: 'retry', attempts: 2 },
      latest_run: {
        trigger: 'retry',
        job_id: 'scan_retry',
        last_started_at: '2026-12-14T10:30:00+00:00',
        last_status: 'ok',
        last_error_kind: null,
      },
    }
    const html = render(<ScanCard data={data} />)
    expect(html).toContain('>Missed<')
    expect(html).toContain('was due 14 Dec, 15:45; it did not start')
    expect(html).toContain('data-testid="scan-latest-run"')
    expect(html).toContain('The latest result came from a retry (waiting for late prices), started 14 Dec, 16:00')
    expect(html).toContain('>Done<')
  })

  it('waiting for prices: shows how many arrived and the reason', () => {
    const data: ScanStatus = {
      ...ranToday,
      latest: {
        ...ranToday.latest!,
        status: 'waiting',
        prices_ready: false,
        arrived_count: 40,
        missing_count: 12,
        stocks_checked: 0,
        skipped_stale_count: null,
        reason: '12 of 52 stocks do not have the 14 Dec price yet',
      },
    }
    const html = render(<ScanCard data={data} />)
    expect(html).toContain('Waiting for prices')
    expect(html).toContain('40 of 52 stocks had the day&#x27;s price (12 missing)')
    expect(html).toContain('Why: 12 of 52 stocks do not have the 14 Dec price yet')
    expect(html).toContain('Skipped, price too old: —')
  })

  it('failed: the scheduled run shows the kind of error, and the error count is shown', () => {
    const data: ScanStatus = {
      ...ranToday,
      scheduled: { ...ranToday.scheduled, last_status: 'failed', last_error_kind: 'OperationalError' },
      latest: { ...ranToday.latest!, status: 'interrupted', error_count: 2 },
    }
    const html = render(<ScanCard data={data} />)
    expect(html).toContain('>Failed<')
    expect(html).toContain('database problem')
    expect(html).toContain('Stopped part-way')
    expect(html).toContain('Errors: 2')
  })

  it('gave up and run records unavailable', () => {
    const data: ScanStatus = {
      ...ranToday,
      runs_available: false,
      latest: { ...ranToday.latest!, status: 'gave_up', reason: 'prices did not arrive by 17:00 IST' },
    }
    const html = render(<ScanCard data={data} />)
    expect(html).toContain('the run records could not be read')
    expect(html).toContain('Did not run')
    expect(html).toContain('Why: prices did not arrive by 17:00 IST')
  })

  it('no scan recorded yet', () => {
    const html = render(<ScanCard data={{ ...ranToday, latest: null }} />)
    expect(html).toContain('No scan result recorded yet.')
  })

  it('the Jobs page shows the card from the scan query', () => {
    const html = render(<Jobs />, undefined, ranToday)
    expect(html).toContain('15:45 scheduled scan')
    expect(html).toContain('Stocks checked: 104')
  })
})
