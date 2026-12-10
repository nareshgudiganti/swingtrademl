// #702: every screen that shows the market reads ONE record for the run: its stored mode and reason, plus the key
// inputs as read for that run. No screen falls back to today's live NIFTY read; a missing input says "not available".
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import type { BrainDecision, BrainRun, MarketContext } from '../api/types'
import { inputLines, NOT_AVAILABLE, trendRegime } from './marketContext'
import Market from './pages/Market'
import MarketNew from './pages/MarketNew'
import Today from './pages/Today'
import { ACTIONABLE } from './recommendationFixtures'

const decision = {
  id: 1, run_id: 'mc1', symbol: 'AAA', kind: 'idea', recommendation: ACTIONABLE, word: 'WATCH', reasons: ['r'],
  entry_low: 100, entry_high: 102, target: 108, stop: 96, qty: 0, horizon_days: 15, confidence: 0.6, honest_score: null,
  evidence_text: null, downgraded_from: null, downgrade_reason: null, overruled_word: null, overrule_reason: null,
  overruled_by: null, overruled_at: null,
} as unknown as BrainDecision

const run = {
  run_id: 'mc1', kind: 'nightly', as_of: '2026-12-08', live: true, ms: 1, error: null, counts: {}, status: 'done',
  started_at: '2026-12-08T13:20:00Z', banner: { mode: 'DEFENSIVE', headline: 'The brain waits for a second day.' },
  book: 'bot', modules: {}, quality: { overall: null, stale: [] }, sectors: [], situations: [], portfolio: {},
  decisions: [decision],
} as unknown as BrainRun

const ctx = (inputs: Partial<MarketContext['inputs']> = {}): MarketContext => ({
  run_id: 'mc1', as_of: '2026-12-08T10:20:00Z', mode: 'DEFENSIVE', reason: 'The brain waits for a second day.',
  label: 'Reconstructed from stored feeds for this run (not stored at decision time)',
  reconstructed: true,
  run_at_ist: '2026-12-08T15:50+05:30',
  missing: { index_close: false, trend: false, volatility: false, breadth_pct: false, fii_net_5d_cr: false, vix: false },
  feeds: [
    { feed: 'nifty', source: 'NIFTY 50 daily candles', latest_date: '2026-12-08', missing: false, inputs: ['index_close'] },
    { feed: 'vix', source: 'INDIA VIX daily candles', latest_date: '2026-12-08', missing: false, inputs: ['vix'] },
    { feed: 'breadth', source: 'watchlist daily candles', latest_date: '2026-12-08', missing: false, inputs: ['breadth_pct'] },
    { feed: 'fii', source: 'institutional flows (FII net buying)', latest_date: '2026-12-05', missing: false, inputs: ['fii_net_5d_cr'] },
  ],
  inputs: { index_close: 24_512, trend: 'up', volatility: 'normal', breadth_pct: 0.42, fii_net_5d_cr: -1500, vix: 14.2, ...inputs },
  not_available: [],
})

// Today's LIVE regime says something different on purpose: no screen may show it.
const LIVE = { regime: 'bearish', volatility_level: 'elevated', nifty_close: 11_111, sma_50: 1, sma_200: 1, as_of: '2026-12-09' }

type Screen = 'market' | 'marketNew' | 'today'
function render(screen: Screen, context: MarketContext | null): string {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['brainLatest', 'nightly'], run)
  client.setQueryData(['marketRegime'], LIVE)
  client.setQueryData(['plan'], { unrestricted: false, can_manage_plans: false, can_see_real_account: false, features: ['trademind'] })
  if (context) client.setQueryData(['brainRunMarket', 'mc1'], context)
  const page = screen === 'market' ? <Market /> : screen === 'marketNew' ? <MarketNew /> : <Today />
  return renderToString(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/trademind/market']}>{page}</MemoryRouter>
    </QueryClientProvider>,
  )
}
const text = (html: string) =>
  html.replace(/<!-- -->/g, '').replace(/<[^>]+>/g, ' ').replace(/&#x27;|&apos;/g, "'").replace(/\s+/g, ' ')

describe('the helpers', () => {
  it('maps the trend to the words the screens use, and unknown to unknown', () => {
    expect(trendRegime(ctx())).toBe('bullish')
    expect(trendRegime(ctx({ trend: 'down' }))).toBe('bearish')
    expect(trendRegime(ctx({ trend: 'sideways' }))).toBe('unknown')
    expect(trendRegime(undefined)).toBe('unknown')
  })
  it('writes breadth, FII and VIX in plain words, and "not available" for a missing one', () => {
    const lines = Object.fromEntries(inputLines(ctx()).map((l) => [l.key, l.text]))
    expect(lines.breadth).toBe('42% of stocks above their 50-day average')
    expect(lines.fii).toContain('sold')
    expect(lines.fii).toContain('1,500 crore')
    expect(lines.vix).toBe('14.2')
    const none = Object.fromEntries(inputLines(ctx({ breadth_pct: null, fii_net_5d_cr: null, vix: null })).map((l) => [l.key, l.text]))
    expect(Object.values(none)).toEqual([NOT_AVAILABLE, NOT_AVAILABLE, NOT_AVAILABLE])
  })
})

describe.each([['Market page, classic look', 'market'], ['Market page, new look', 'marketNew']] as const)('%s', (_n, screen) => {
  it('shows the NIFTY close and inputs as read for the run, not the live regime', () => {
    const t = text(render(screen, ctx()))
    expect(t).toContain('24,512')
    expect(t).toContain('42% of stocks above their 50-day average')
    expect(t).toContain('14.2')
    expect(t).not.toContain('11,111')
    expect(t).toContain('Reconstructed from stored feeds for this run (not stored at decision time)')
    expect(t).toContain('Run mc1')
    expect(t).toContain('NIFTY 50 daily candles: latest 2026-12-08')
    expect(t).toContain('institutional flows (FII net buying): latest 2026-12-05')
  })
  it('says "not available" for a missing input and never falls back to the live regime', () => {
    const t = text(render(screen, ctx({ index_close: null, trend: null, volatility: null, breadth_pct: null, vix: null })))
    expect(t).toContain(NOT_AVAILABLE)
    expect(t).not.toContain('11,111')
    expect(t).not.toMatch(/falling market/) // the live regime said bearish
  })
})

describe('the classic Today market view', () => {
  it('reads the trend from the run record, not the live regime', () => {
    const up = text(render('today', ctx({ trend: 'up' })))
    expect(up).toContain('Bullish')
    expect(up).not.toContain('Bearish') // the live regime in the cache said bearish
    expect(up).toContain('Reconstructed from stored feeds for this run (not stored at decision time)')
  })
})

describe('the label and the missing flags always appear', () => {
  const gone = (): MarketContext => ({
    ...ctx({ index_close: null, trend: null, volatility: null, breadth_pct: null, fii_net_5d_cr: null, vix: null }),
    missing: { index_close: true, trend: true, volatility: true, breadth_pct: true, fii_net_5d_cr: true, vix: true },
    feeds: ctx().feeds.map((f) => ({ ...f, latest_date: null, missing: true })),
    not_available: ['index_close', 'trend', 'volatility', 'breadth_pct', 'fii_net_5d_cr', 'vix'],
  })
  it.each([['market'], ['marketNew']] as const)('%s: reconstructed label, run id, IST time and a missing mark per feed', (screen) => {
    const html = render(screen, gone())
    const t = text(html)
    expect(t).toContain('Reconstructed from stored feeds for this run (not stored at decision time)')
    expect(t).toContain('Run mc1')
    expect(t).toContain('IST')
    for (const source of ['NIFTY 50 daily candles', 'INDIA VIX daily candles', 'watchlist daily candles', 'institutional flows (FII net buying)']) {
      expect(t).toContain(`${source}: missing`)
    }
    expect(html.match(/data-missing="true"/g)).toHaveLength(4)
    expect(t.match(/not available/g)!.length).toBeGreaterThanOrEqual(3) // breadth, FII, VIX lines
  })
  it('never calls the numbers the exact inputs of the decision', () => {
    const t = text(render('market', ctx()))
    expect(t).not.toMatch(/the inputs (the )?decision used|exact inputs/i)
  })
})
