import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import { StockProfileContext, marketLine, sectorLine } from './StockProfileContext'

const clean = (s: string) => s.replace(/<!-- -->/g, '')

describe('stock profile market and sector lines', () => {
  const night = { status: 'available' as const, run_id: 1, run_date: '2026-12-09', run_at: '2026-12-09T15:50+05:30' }
  it('says it is the last nightly Brain decision, with its date and time, never the live market', () => {
    const t = marketLine({ ...night, mode: 'DEFENSIVE', reason: 'NIFTY fell 3% today — a crash day, so no new buys.' })
    expect(t).toBe('Market mood at the last nightly Brain decision (9 Dec 2026, 3:50 pm IST): careful. The Brain said then: “NIFTY fell 3% today — a crash day, so no new buys.” This is not the live market.')
    for (const mode of ['NORMAL', 'DEFENSIVE', 'NO_NEW_TRADES'] as const) {
      const line = marketLine({ ...night, mode, reason: null })
      expect(line).not.toMatch(/today|right now/i)
      expect(line).toContain('not the live market')
    }
  })
  it('an older server without the time still gives the date', () => {
    expect(marketLine({ status: 'available', run_id: 1, run_date: '2026-12-09', mode: 'NORMAL', reason: null })).toContain('(9 Dec 2026): normal.')
  })
  it('missing market states are explicit', () => {
    expect(marketLine({ status: 'no_run', run_id: null, run_date: null, mode: null, reason: null })).toContain('no nightly Brain run')
    expect(marketLine({ ...night, mode: null, reason: null })).toBe('Market mood at the last nightly Brain decision (9 Dec 2026, 3:50 pm IST): not recorded.')
    expect(marketLine(undefined)).toBe('Market mood: not available.')
  })
  it('a stricter daytime check is its own warning line, with its own date and time', () => {
    const check = { run_id: 2, run_at: '2026-12-10T13:45+05:30', mode: 'NO_NEW_TRADES' as const, reason: 'The market fell sharply.' }
    const html = clean(renderToString(<StockProfileContext market={{ ...night, mode: 'NORMAL', reason: null, stricter_daytime_check: check }} sector={undefined} />))
    expect(html).toContain('A newer Brain check (10 Dec 2026, 1:45 pm IST) was stricter: new buys are paused. The Brain said then: “The market fell sharply.”')
    expect(html).toContain('last nightly Brain decision (9 Dec 2026, 3:50 pm IST): normal')
    expect(clean(renderToString(<StockProfileContext market={{ ...night, mode: 'NORMAL', reason: null }} sector={undefined} />))).not.toContain('newer Brain check')
  })
  it('ranked strong sector, ranked weak sector, no sector, not ranked', () => {
    const base = { sector: 'NIFTY BANK', name: 'Banks', of_total: 12, rotation: 'leading' as const }
    expect(sectorLine({ ...base, status: 'ranked', rank: 2, in_top_sectors: true })).toBe('Sector: Banks, among the strongest this week (number 2 of 12), leading.')
    expect(sectorLine({ ...base, status: 'ranked', rank: 9, in_top_sectors: false, rotation: 'lagging' })).toContain('not among the strongest this week (number 9 of 12), lagging')
    expect(sectorLine({ status: 'no_sector', sector: null, rank: null, in_top_sectors: null })).toBe('Sector: No sector.')
    expect(sectorLine({ status: 'not_ranked', sector: 'X', name: null, rank: null, in_top_sectors: null })).toContain('not ranked')
    expect(sectorLine(null)).toBe('Sector: not available.')
  })
  it('renders both lines', () => {
    const html = clean(renderToString(<StockProfileContext market={undefined} sector={undefined} />))
    expect(html).toContain('profile-market')
    expect(html).toContain('profile-sector')
  })
})
