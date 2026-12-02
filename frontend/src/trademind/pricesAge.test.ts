import { describe, expect, it } from 'vitest'

import type { BarFreshness } from '../api/types'
import { dayLabel, istToday, pricesAge } from './pricesAge'

// October 2026: Fri 2 Oct is a holiday (Gandhi Jayanti). Trading days below are what GET /market/session sends,
// newest first.
const BEFORE_MON_CLOSE = ['2026-10-16', '2026-10-15', '2026-10-14', '2026-10-13', '2026-10-12']
const AFTER_MON_CLOSE = ['2026-10-19', ...BEFORE_MON_CLOSE]

describe('pricesAge — how old the prices are, in trading days', () => {
  it('Monday morning showing Friday’s close is up to date', () => {
    const a = pricesAge({ latestCandleDate: '2026-10-16', today: '2026-10-19', recentClosedTradingDays: BEFORE_MON_CLOSE })
    expect(a).toMatchObject({ tone: 'fresh', days: 0, label: 'Prices from the Fri 16 Oct close', short: 'Prices: 16 Oct' })
  })

  it('says yesterday’s close in words on a Tuesday morning', () => {
    const a = pricesAge({ latestCandleDate: '2026-10-19', today: '2026-10-20', recentClosedTradingDays: AFTER_MON_CLOSE })
    expect(a).toMatchObject({ tone: 'fresh', days: 0, label: "Prices from yesterday's close" })
  })

  it('after 15:40 on a trading day, the previous close is 1 day old but not amber (today’s arrives overnight)', () => {
    const a = pricesAge({ latestCandleDate: '2026-10-16', today: '2026-10-19', recentClosedTradingDays: AFTER_MON_CLOSE })
    expect(a).toMatchObject({ tone: 'fresh', days: 1, label: 'Prices are 1 day old', short: '1 day old' })
    expect(a.detail).toContain('arrive overnight')
  })

  it('Tuesday morning still on Friday’s close is stale (Monday finished without new prices)', () => {
    const a = pricesAge({ latestCandleDate: '2026-10-16', today: '2026-10-20', recentClosedTradingDays: AFTER_MON_CLOSE })
    expect(a).toMatchObject({ tone: 'stale', days: 1 })
  })

  it('counts two missed trading days in amber', () => {
    const a = pricesAge({ latestCandleDate: '2026-10-14', today: '2026-10-19', recentClosedTradingDays: BEFORE_MON_CLOSE })
    expect(a).toMatchObject({ tone: 'stale', days: 2, label: 'Prices are 2 days old', short: '2 days old' })
    expect(a.detail).toContain('Wed 14 Oct')
  })

  it('skips holidays: Thu 1 Oct is fresh on Mon 5 Oct morning because Fri 2 Oct was a holiday', () => {
    const a = pricesAge({ latestCandleDate: '2026-10-01', today: '2026-10-05', recentClosedTradingDays: ['2026-10-01', '2026-09-30'] })
    expect(a).toMatchObject({ tone: 'fresh', days: 0 })
  })

  it('prices older than the whole calendar list show the date instead of a count', () => {
    const a = pricesAge({ latestCandleDate: '2026-09-01', today: '2026-10-19', recentClosedTradingDays: BEFORE_MON_CLOSE })
    expect(a).toMatchObject({ tone: 'stale', label: 'Prices last updated Tue 1 Sep', short: 'Old: 1 Sep' })
  })

  it('no prices at all is amber', () => {
    const a = pricesAge({ latestCandleDate: null, today: '2026-10-19', recentClosedTradingDays: BEFORE_MON_CLOSE })
    expect(a).toMatchObject({ tone: 'stale', days: null, label: 'No prices yet' })
  })

  it('formats dates and India’s today', () => {
    expect(dayLabel('2026-10-16')).toBe('Fri 16 Oct')
    // 19:00 UTC on 18 Oct is already 00:30 on 19 Oct in India.
    expect(istToday(new Date('2026-10-18T19:00:00Z'))).toBe('2026-10-19')
    expect(istToday(new Date('2026-10-18T18:00:00Z'))).toBe('2026-10-18')
  })
})

// The server's one freshness answer (core/bar_freshness.py, #316/#353) wins when it is sent.
const SAT_DAYS = ['2026-11-27', '2026-11-26', '2026-11-25']
function server(
  status: BarFreshness['status'],
  latest: string | null,
  behind: number | null,
  reason = 'Server reason.',
): BarFreshness {
  return { status, expected_session: '2026-11-27', latest_available: latest, due_session: '2026-11-26', sessions_behind: behind, reason }
}

describe('pricesAge — with the server freshness answer', () => {
  it('a bar still awaited before it is due is not amber, even on a Saturday', () => {
    const a = pricesAge({
      latestCandleDate: '2026-11-26',
      today: '2026-11-28',
      recentClosedTradingDays: SAT_DAYS,
      freshness: server('awaiting', '2026-11-26', 1, 'The 27 Nov closing prices have not arrived yet; showing the 26 Nov close.'),
    })
    expect(a.tone).toBe('fresh')
    expect(a.label).toBe('Prices are 1 day old')
    expect(a.detail).toContain('have not arrived yet')
  })

  it('a stale answer is amber with the trading-day count', () => {
    const a = pricesAge({ latestCandleDate: '2026-11-25', today: '2026-11-30', recentClosedTradingDays: SAT_DAYS, freshness: server('stale', '2026-11-25', 2) })
    expect(a.tone).toBe('stale')
    expect(a.label).toBe('Prices are 2 days old')
  })

  it('an incomplete bar is amber and says why', () => {
    const a = pricesAge({ latestCandleDate: '2026-11-27', today: '2026-11-27', recentClosedTradingDays: SAT_DAYS, freshness: server('incomplete', '2026-11-27', 0, 'The newest bar is from a session still trading.') })
    expect(a.tone).toBe('stale')
    expect(a.label).toBe('Prices incomplete')
    expect(a.detail).toContain('still trading')
  })

  it('missing is the no-prices answer', () => {
    const a = pricesAge({ latestCandleDate: null, today: '2026-11-28', recentClosedTradingDays: SAT_DAYS, freshness: server('missing', null, null) })
    expect(a.label).toBe('No prices yet')
  })

  it('current keeps the close wording', () => {
    const a = pricesAge({ latestCandleDate: '2026-11-27', today: '2026-11-28', recentClosedTradingDays: SAT_DAYS, freshness: server('current', '2026-11-27', 0) })
    expect(a.tone).toBe('fresh')
    expect(a.label).toBe('Prices from yesterday’s close'.replace('’', "'"))
  })
})
