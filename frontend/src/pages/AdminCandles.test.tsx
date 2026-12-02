import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import adminSource from './AdminUsers.tsx?raw'
import pageSource from './AdminCandles.tsx?raw'
import { CandleLogView, type CandleLog } from './AdminCandles'

const DATA: CandleLog = {
  window_days: 30,
  late_rule: 'A day’s price bar is late when it first reached us after 09:15 IST on the next trading day.',
  history_rule: 'Bars that reached us more than 7 days late are history loaded later, grouped per stock.',
  unknown_note: 'Bars stored before arrival times were recorded have no arrival time, so they are not listed.',
  late_total: 1,
  late: [
    {
      symbol: 'KEI',
      day: '2026-11-25',
      due_by: '2026-11-26T09:15:00+05:30',
      received_at: '2026-11-26T10:00:00+05:30',
      late_by_hours: 0.8,
    },
  ],
  history_loaded_later: [
    { symbol: 'NEWCO', bars: 60, first_day: '2026-09-01', last_day: '2026-11-20', received_at: '2026-11-27T11:30:00+05:30' },
  ],
  corrections_total: 250,
  corrections: [
    {
      id: 7,
      symbol: 'HUL',
      day: '2026-11-26',
      corrected_at: '2026-11-26T19:30:00+05:30',
      old_close: 1234.5000001,
      new_close: 1259.19,
      close_change_pct: 0.02,
      old_volume: 12345678,
      new_volume: 12,
    },
  ],
}

describe('admin late and corrected prices (#565)', () => {
  it('is a tab of the admin screen and calls only the read route', () => {
    expect(adminSource).toContain('<AdminCandles')
    expect(pageSource).toContain("'/admin/console/candle-log'")
    expect(pageSource).not.toMatch(/method:\s*'(PUT|POST|DELETE|PATCH)'/)
  })
  it('shows the rule, the late bar on its India day and the before/after of a correction', () => {
    const html = renderToStaticMarkup(<CandleLogView data={DATA} />)
    expect(html).toContain('09:15 IST')
    expect(html).toContain('KEI')
    expect(html).toContain('25 Nov 2026')
    expect(html).toContain('0.8 hours')
    expect(html).toContain('₹1,234.5 → ₹1,259.19')
    expect(html).toContain('1,23,45,678 → 12')
    expect(html).toContain('NEWCO')
    expect(html).toContain('Showing the newest 1 of 250.')
    expect(html).toContain('+2.00%')
    expect(html).not.toContain('<button')
  })
  it('says so plainly when there is nothing to show', () => {
    const html = renderToStaticMarkup(<CandleLogView data={{ ...DATA, late: [], late_total: 0, history_loaded_later: [], corrections: [], corrections_total: 0 }} />)
    expect(html).toContain('No late prices in this period.')
    expect(html).toContain('No corrected prices in this period.')
    expect(html).toContain('No history loaded later in this period.')
  })
})

describe('when prices first reached us (#316: measured, not assumed)', () => {
  const TIMED: CandleLog = {
    ...DATA,
    arrival_timing: {
      note: 'When our downloads first saw each day’s bars, not the provider’s publication time.',
      first_bucket_counts: { same_day: 1, before_next_open: 0, after_next_open: 1 },
      sessions: [
        { day: '2026-11-20', first_received: '2026-11-23T15:41:00+05:30', first_bucket: 'after_next_open', same_day: 0, before_next_open: 0, after_next_open: 3 },
        { day: '2026-11-19', first_received: '2026-11-19T15:41:00+05:30', first_bucket: 'same_day', same_day: 40, before_next_open: 1, after_next_open: 0 },
      ],
    },
  }
  it('shows the summary counts, each session and the caveat', () => {
    const html = renderToStaticMarkup(<CandleLogView data={TIMED} />)
    expect(html).toContain('When prices first reached us')
    expect(html).toContain('not the provider’s publication time')
    expect(html).toContain('Same day: 1 session')
    expect(html).toContain('After the next open: 1 session')
    expect(html).toContain('19 Nov 2026')
    expect(html).toContain('>40<')
  })
  it('an older server without timing shows the page as before', () => {
    expect(renderToStaticMarkup(<CandleLogView data={DATA} />)).not.toContain('When prices first reached us')
  })
})

describe('watchlist price coverage (one freshness contract, #353)', () => {
  const COVERED: CandleLog = {
    ...DATA,
    coverage: {
      expected_session: '2026-12-01',
      due_session: '2026-11-30',
      counts: { current: 40, awaiting: 3, stale: 1, missing: 1, incomplete: 0 },
      market_wide_gap: null,
      note: null,
      stocks: [
        { symbol: 'NEWCO', status: 'missing', expected_session: '2026-12-01', latest_available: null, due_session: '2026-11-30', sessions_behind: null, reason: 'No price data on file.' },
        { symbol: 'OLDCO', status: 'stale', expected_session: '2026-12-01', latest_available: '2026-11-20', due_session: '2026-11-30', sessions_behind: 6, reason: 'Out of date: the newest prices are from the 20 Nov close, 6 trading days behind.' },
        { symbol: 'FINE', status: 'current', expected_session: '2026-12-01', latest_available: '2026-12-01', due_session: '2026-11-30', sessions_behind: 0, reason: 'Up to date.' },
      ],
    },
  }
  it('shows the counts in plain words and lists only the stocks that are not up to date', () => {
    const html = renderToStaticMarkup(<CandleLogView data={COVERED} />)
    expect(html).toContain('Are the watchlist prices in?')
    expect(html).toContain('Up to date: 40')
    expect(html).toContain('Waiting for the day’s prices: 3')
    expect(html).toContain('Out of date: 1')
    expect(html).toContain('No prices at all: 1')
    expect(html).toContain('NEWCO')
    expect(html).toContain('6 trading days behind')
    expect(html).not.toContain('FINE')
  })
  it('names a market-wide gap', () => {
    const gap = { ...COVERED, coverage: { ...COVERED.coverage!, market_wide_gap: '2026-11-30', note: 'No stock has prices for 30 Nov. That usually means an unlisted market closure.' } }
    expect(renderToStaticMarkup(<CandleLogView data={gap} />)).toContain('unlisted market closure')
  })
})
