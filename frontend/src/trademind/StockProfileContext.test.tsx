import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import { StockProfileContext, marketLine, sectorLine } from './StockProfileContext'

const clean = (s: string) => s.replace(/<!-- -->/g, '')

describe('stock profile market and sector lines', () => {
  it('careful market gives the reason', () => {
    const t = marketLine({ status: 'available', run_id: 1, run_date: '2026-12-09', mode: 'DEFENSIVE', reason: 'Fewer than half of stocks are above their 50-day average.' })
    expect(t).toBe('Market today: careful, because fewer than half of stocks are above their 50-day average (Brain run of 9 Dec).')
  })
  it('paused market (member wording) and normal market', () => {
    expect(marketLine({ status: 'available', run_id: 1, run_date: null, mode: 'NO_NEW_TRADES', reason: 'New buys are paused.' })).toContain('new buys are paused, because new buys are paused')
    expect(marketLine({ status: 'available', run_id: 1, run_date: null, mode: 'NORMAL', reason: null })).toBe('Market today: normal.')
  })
  it('missing market states are explicit', () => {
    expect(marketLine({ status: 'no_run', run_id: null, run_date: null, mode: null, reason: null })).toContain('no Brain run')
    expect(marketLine(undefined)).toBe('Market today: not available.')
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
