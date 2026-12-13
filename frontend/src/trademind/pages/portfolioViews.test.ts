import { describe, expect, it } from 'vitest'

import type { ClosedBlock } from '../../api/types'
import reportsSource from '../../pages/Reports.tsx?raw'
import insightsSource from './PortfolioInsights.tsx?raw'
import soldSource from './RealSoldResults.tsx?raw'
import viewsSource from './portfolioViews.ts?raw'
import { allocationBySector, allocationByStock, closedFromServer, winRateText } from './portfolioViews'

const held = [
  { symbol: 'AAA', sector: 'Banks', current_value: 600 },
  { symbol: 'BBB', sector: 'Banks', current_value: 200 },
  { symbol: 'CCC', sector: null, current_value: 200 },
]

describe('allocation rings', () => {
  it('splits the money by stock, biggest first, adding to 100%', () => {
    const s = allocationByStock(held)
    expect(s.map((x) => x.name)).toEqual(['AAA', 'BBB', 'CCC'])
    expect(s[0]?.pct).toBeCloseTo(60)
    expect(s.reduce((t, x) => t + x.pct, 0)).toBeCloseTo(100)
  })

  it('groups by sector and names a missing sector Unclassified', () => {
    const s = allocationBySector(held)
    expect(s.map((x) => [x.name, Math.round(x.pct)])).toEqual([
      ['Banks', 80],
      ['Unclassified', 20],
    ])
  })

  it('folds the long tail into Others', () => {
    const many = Array.from({ length: 12 }, (_, i) => ({ symbol: `S${i}`, current_value: 100 - i }))
    const s = allocationByStock(many, 5)
    expect(s).toHaveLength(5)
    expect(s[4]?.name).toBe('Others')
    expect(s.reduce((t, x) => t + x.pct, 0)).toBeCloseTo(100)
  })

  it('returns nothing for an empty or zero-value book', () => {
    expect(allocationByStock([])).toEqual([])
    expect(allocationBySector([{ symbol: 'X', current_value: 0 }])).toEqual([])
  })
})

describe('closed-trade scoreboard from the server (post-release contract section 3)', () => {
  const block = (over: Partial<ClosedBlock> = {}): ClosedBlock => ({
    count: 4, wins: 2, losses: 2, win_rate_pct: 50, net: 500, avg_win: 400, avg_loss: -150,
    best: { symbol: 'FICTOA', net: 500 }, worst: { symbol: 'FICTOB', net: -200 }, ...over,
  })

  it('renames the server block for the screens and works nothing out', () => {
    expect(closedFromServer(block())).toEqual({
      count: 4, wins: 2, losses: 2, winRate: 50, net: 500, avgWin: 400, avgLoss: -150,
      best: { symbol: 'FICTOA', net: 500 }, worst: { symbol: 'FICTOB', net: -200 },
    })
  })

  it('a missing block (older server) is null, never a rate worked out here', () => {
    expect(closedFromServer(undefined)).toBeNull()
    expect(closedFromServer(null)).toBeNull()
  })

  it('a null rate says "No finished trades yet", never 0', () => {
    expect(winRateText(null)).toBe('No finished trades yet')
    expect(winRateText(null)).not.toMatch(/0%/)
    expect(winRateText(62.4)).toBe('62%')
    expect(winRateText(0)).toBe('0%') // a real 0% (trades finished, none won) is still shown as 0%
  })

  it('no screen file works out a win from the rows any more', () => {
    for (const src of [viewsSource, reportsSource, insightsSource, soldSource]) {
      expect(src).not.toMatch(/filter\(\(t\) => t\.is_win\)/)
      expect(src).not.toMatch(/is_win\)\.length/)
    }
  })
})
