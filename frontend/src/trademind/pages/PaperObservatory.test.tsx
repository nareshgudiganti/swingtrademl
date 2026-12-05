// #284 G12: the Paper Trading Observatory page, drawn from cached data (no network), in the Observatory tests' style.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import type { PaperPortfolioDetail, PaperRunSummary } from '../paperObservatory'
import { PAPER_BANNER } from '../paperObservatory'
import PaperObservatory, { PortfolioBody } from './PaperObservatory'
import { visibleNav } from '../newMenu'
import { ADMIN_SECTION } from '../menu'
import appSource from '../TradeMindApp.tsx?raw'

const text = (html: string) =>
  html.replace(/<!-- -->/g, '').replace(/<[^>]+>/g, ' ').replace(/&#x27;|&apos;/g, "'").replace(/&amp;/g, '&').replace(/\s+/g, ' ')

function render(seed: (c: QueryClient) => void): string {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  seed(client)
  return text(renderToString(<QueryClientProvider client={client}><PaperObservatory /></QueryClientProvider>))
}

const oldRun = {
  id: 7, run_key: 'p5d-dry-1', rule_version: 'hz-rules-v1:5D', policy_version: null, research_only: false,
  horizon_days: 5, prediction_horizon_days: null, holding_period_sessions: null,
  model: { id: null, name: null, version: null, role: null, train_end: null }, run_kind: null,
  first_session: '2026-06-01', last_session: '2026-08-31', created_at: '2026-12-04T10:00:00+00:00',
  details_recorded: false, portfolios: 100, validation_portfolios: 1,
} as const

const group = (policy: string, label: string, ret: number) => ({
  policy, label, portfolios: 33, zero_trade_portfolios: 0, mean_return: ret, worst_drawdown: 0.12, mean_drawdown: 0.05,
  completed_trades: 40, win_rate: 0.45, blocked: { brain_word: 3, risk_gate: 1, account_rule: 6, total: 10 },
  blocked_causes_recorded: false,
  equity_curve: [{ date: '2026-06-01', value: 100, portfolios: 11 }, { date: '2026-06-02', value: 101.5, portfolios: 22 }],
})

const summary: PaperRunSummary = {
  run: { ...oldRun },
  groups: [group('momentum', 'Momentum', 0.01), group('model_only', 'Model only', 0.023), group('brain_filtered', 'Brain-filtered', -0.004)],
  portfolios: [
    { id: 11, persona_key: 'syn-001', setup_key: 'setup-01', policy: 'momentum', balance_inr: 10000, start_offset: 0,
      counts_in_comparison: true, final_equity: 10100, return: 0.01, max_drawdown: 0.03, fills: 4, completed_trades: 3, wins: 2,
      blocked: { brain_word: 0, risk_gate: 0, account_rule: 1 }, blocked_causes_recorded: false, days: 60 },
  ],
  validation_excluded: [{ id: 99, persona_key: 'syn-100', setup_key: 'setup-19', policy: 'model_only' }],
  starts: [0, 2, 4],
  balances: [10000, 25000, 50000, 100000, 200000, 300000, 500000, 1000000, 2500000, 5000000, 10000000],
  market_mode_coverage: { source: null, counts: null, note: 'Not recorded for this run' },
  provenance_mix: { source: null, counts: null, note: 'Not recorded for this run' },
  limitations: { source: 'standard', items: ["Historical watchlist membership is not available; today's list is used (survivor bias)."] },
}

describe('Paper Trading Observatory page', () => {
  it('shows the banner, the run, the three groups, the statistics wording and the limitations', () => {
    const html = render((c) => {
      c.setQueryData(['paper-runs'], { runs: [oldRun] })
      c.setQueryData(['paper-run', 7], summary)
    })
    expect(html).toContain(PAPER_BANNER)
    expect(html).toContain('Paper Trading Observatory')
    expect(html).toContain('p5d-dry-1 · hz-rules-v1:5D · 2026-06-01 to 2026-08-31')
    for (const label of ['Momentum', 'Model only', 'Brain-filtered']) expect(html).toContain(label)
    expect(html).toContain('2.30%')
    expect(html).toContain('-0.40%')
    expect(html).toContain('The three groups are the comparison.')
    expect(html).toContain('The 3 start days are repeats of the same comparison, and the 11 balances are sizing scenarios')
    expect(html).toMatch(/not 100 independent experiments/)
    expect(html).toContain('Left out of every figure: the validation portfolio (syn-100, setup-19)')
    expect(html).toContain('survivor bias')
    expect(html).toContain('Standard list (this run did not record its own)')
    // an old run: nothing invented
    expect(html).toContain('Not recorded for this run')
    expect(html).toContain('worked out from the stored reason text')
  })

  it('shows the new details when the run recorded them', () => {
    const run = {
      ...oldRun, policy_version: 'brain-plan-v1', run_kind: 'historical' as const, holding_period_sessions: 15,
      prediction_horizon_days: 5, details_recorded: true,
      model: { id: 2, name: 'lgbm-5d', version: 'v7', role: 'main', train_end: '2026-05-29' },
    }
    const html = render((c) => {
      c.setQueryData(['paper-runs'], { runs: [run] })
      c.setQueryData(['paper-run', 7], {
        ...summary, run,
        market_mode_coverage: { source: 'run', counts: { recorded: 3, derived: 50, unknown: 2 } },
        provenance_mix: { source: 'run', counts: { post_training_replay: 120 } },
        limitations: { source: 'run', items: ['Only this run.'] },
      })
    })
    expect(html).toContain('brain-plan-v1')
    expect(html).toContain('lgbm-5d · version v7 (main) · trained on data up to 2026-05-29')
    expect(html).toContain('Historical replay (past days)')
    expect(html).toContain('up to 15 trading days')
    expect(html).toContain('Worked out afterwards: 50')
    expect(html).toContain('Replayed after the model was trained: 120')
    expect(html).toContain('Recorded with this run')
  })

  it('says plainly when no run is stored', () => {
    const html = render((c) => c.setQueryData(['paper-runs'], { runs: [] }))
    expect(html).toContain(PAPER_BANNER)
    expect(html).toContain('No simulation run is stored yet.')
  })

  it('shows a loading state before the runs arrive', () => {
    const html = render(() => {})
    expect(html).toContain('Loading the stored runs')
  })
})

describe('portfolio drill-down', () => {
  it('lists buys with a trace button, sales, and held-back picks with their reasons', () => {
    const d: PaperPortfolioDetail = {
      portfolio: { id: 11, persona_key: 'syn-001', setup_key: 'setup-01', policy: 'brain_filtered', balance_inr: 10000,
        start_offset: 0, counts_in_comparison: true, max_drawdown: 0.031 },
      days: [{ date: '2026-06-01', cash: 10000, equity: 10000, halted: false, market_mode: 'NORMAL', mode_source: null }],
      holdings: [{ date: '2026-06-02', positions: [{ security_id: 1, symbol: 'INFY', qty: 3, mark: 1500, value: 4500, half_done: false, stale: false }] }],
      fills: [{ id: 5, date: '2026-06-02', security_id: 1, symbol: 'INFY', qty: 3, price: 1490, charges: 5, cost: 4475,
        horizon_record_id: 77, rule_ref: null, prediction_id: null, provenance: null }],
      exits: [{ id: 6, date: '2026-06-09', security_id: 1, symbol: 'INFY', reason: 'half_out', qty: 1, price: 1570, proceeds: 1565,
        stale: false, horizon_record_id: 77, rule_ref: null, prediction_id: null, provenance: null }],
      blocks: [{ date: '2026-06-03', seq: 0, security_id: 2, symbol: 'TCS', reason: 'held_back: brain check: WATCH',
        cause: 'brain_word', cause_recorded: false, horizon_record_id: 78, rule_ref: null, prediction_id: null, provenance: null }],
      brain_days: [], brain_days_recorded: false, not_applied: ['Regime deployable ceiling'],
    }
    const html = text(renderToString(
      <QueryClientProvider client={new QueryClient()}><PortfolioBody d={d} onFill={() => {}} /></QueryClientProvider>,
    ))
    expect(html).toContain('syn-001')
    expect(html).toContain('Trace')
    expect(html).toContain('Sold half (partial profit)')
    expect(html).toContain('The Brain said no *')
    expect(html).toContain('held_back: brain check: WATCH')
    expect(html).toContain('INFY 3 shares')
    expect(html).toContain('Regime deployable ceiling')
  })
})

describe('navigation', () => {
  it('is an owner-only page next to the Brain Observatory, routed behind the owner check', () => {
    expect(ADMIN_SECTION.pages).toContainEqual({ to: '/trademind/paper-observatory', label: 'Paper observation' })
    // Admin only (owner decision 2026-12-05): not listed under Evidence, and no Admin entry for anyone else.
    const evidence = visibleNav(true).find((n) => n.id === 'evidence')!
    expect(evidence.pages.map((p) => p.to)).not.toContain('/trademind/paper-observatory')
    expect(visibleNav(false).some((n) => n.id === 'admin')).toBe(false)
    expect(appSource).toContain('<Route path="paper-observatory" element={ownerConsole ? <PaperObservatory /> : <Navigate')
  })
})
