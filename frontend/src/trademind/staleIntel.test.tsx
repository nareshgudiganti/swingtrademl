// #390 M2: a stale record is never a recommendation; Reports links a finished result by the stock's symbol valid today.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import type { IntelRecord, StockIntelligenceCollection, StockIntelligenceRow } from '../api/stockIntelligence'
import HoldingIntelLine, { type HeldIntel } from './HoldingIntelLine'
import ResearchOutcomes from './ResearchOutcomes'
import { BrainRow } from './ObservatoryStockTrace'
import { IntelDetailView } from './StockIntelPanel'
import { recordBadge } from './intelLabels'

const rec = (h: 5 | 10 | 15, over: Partial<IntelRecord> = {}): IntelRecord => ({
  source: 'horizon_record', provenance: { table: 'horizon_records', id: h }, session_date: '2026-10-20', horizon_days: h,
  decision: 'TRADE', decision_hidden: false, reason: null, score: 70, model: { id: 1, name: `m${h}`, version: '1' },
  policy_code: null, plan: null, revision: 1, research_only: false, scan_key: null, input_cutoff: null, due_session: null,
  evidence_status: 'available', evidence_reason: null, actionable: true, label: '', age_sessions: 0, stale: false,
  ...over,
})

const row = (latest: IntelRecord, identity: Record<string, unknown> = {}): StockIntelligenceRow => ({
  identity: { security_id: 7, symbol: 'KEI', name: 'KEI', status: 'active', ...identity },
  context: { state: 'fresh', latest_bar_date: '2026-12-04', latest_close: 100, latest_closed_session: '2026-12-04', source: 'candles' },
  horizons: { '5': { horizon_days: 5, research_only: false, status: 'recorded', latest, scores: [] } },
}) as StockIntelligenceRow

const coll = (stocks: StockIntelligenceRow[]): StockIntelligenceCollection => ({
  as_of: '2026-12-04', filters: { horizons: [], session: null, state: null }, total: stocks.length, limit: 200, offset: 0,
  next_offset: null, universe_capped: false, unresolved_symbols: [], stocks, limitations: [], audience: 'owner',
})

const html = (el: React.ReactElement) => renderToString(el).replace(/<!-- -->/g, '')

describe('recordBadge on a stale record', () => {
  it('shows the date and "old result", never "Recommendation"', () => {
    const badge = recordBadge(rec(5, { stale: true }))
    expect(badge).toBe('20 Oct · old result')
    expect(badge).not.toContain('Recommendation')
  })

  it('a live actionable record still says Recommendation', () => {
    expect(recordBadge(rec(5))).toBe('Recommendation')
  })

  it('without a date it still says old result', () => {
    expect(recordBadge({ actionable: true, research_only: false, evidence_status: 'available', stale: true })).toBe('Old result')
  })
})

describe('the Portfolio line on a stale record', () => {
  const intel = (r: StockIntelligenceRow): HeldIntel => ({
    ready: true,
    bySymbol: new Map([[r.identity.symbol!.toUpperCase(), r]]),
    byId: new Map([[r.identity.security_id!, r]]),
  })

  it('shows no decision word and no Recommendation, but the date and "old result"', () => {
    const out = html(<HoldingIntelLine symbol="KEI" securityId={7} intel={intel(row(rec(5, { stale: true })))} />)
    expect(out).toContain('old result')
    expect(out).not.toContain('Recommendation')
    expect(out).not.toContain('TRADE')
  })

  it('shows the date once for a stale record, in the badge', () => {
    const out = html(<HoldingIntelLine symbol="KEI" securityId={7} intel={intel(row(rec(5, { stale: true })))} />)
    expect(out).toContain('20 Oct · old result')
    expect(out).not.toContain('2026-10-20')
  })

  it('a live record still shows its session date', () => {
    expect(html(<HoldingIntelLine symbol="KEI" securityId={7} intel={intel(row(rec(5)))} />)).toContain('2026-10-20')
  })

  it('a live record keeps its decision word and badge', () => {
    const out = html(<HoldingIntelLine symbol="KEI" securityId={7} intel={intel(row(rec(5)))} />)
    expect(out).toContain('TRADE')
    expect(out).toContain('Recommendation')
  })
})

describe('Reports links a finished result by the symbol valid today', () => {
  const finished = (identity: Record<string, unknown>) =>
    row(rec(5, { stale: true, lifecycle: { state: 'completed', due_session: null, sessions_elapsed: 5, exit_reason: 'target', gross_return: 0.05 } }), identity)
  const draw = (r: StockIntelligenceRow) => {
    const qc = new QueryClient()
    qc.setQueryData(['stock-intel-finished'], coll([r]))
    return html(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <ResearchOutcomes sealed={false} />
        </MemoryRouter>
      </QueryClientProvider>,
    )
  }

  it('on the day of a rename the link opens the new symbol, not the one of the last closed session', () => {
    const out = draw(finished({ symbol: 'OLDSYM', current_symbol: 'NEWSYM' }))
    expect(out).toContain('/trademind/stock/NEWSYM')
    expect(out).not.toContain('/trademind/stock/OLDSYM')
  })

  it('an older server without current_symbol still links by the row symbol', () => {
    expect(draw(finished({ symbol: 'KEI' }))).toContain('/trademind/stock/KEI')
  })

  it('a finished result reads as an old result, not a recommendation', () => {
    const out = draw(finished({ symbol: 'KEI' }))
    expect(out).toContain('old result')
    expect(out).not.toContain('Recommendation')
  })
})

describe('the Brain assessment lines on a stale assessment', () => {
  const brain = (over: Record<string, unknown> = {}) =>
    ({
      source: 'brain_horizon_decision', provenance: { table: 'brain_horizon_decisions', id: 3, run_id: 'r' }, session_date: '2026-10-20',
      horizon_days: 5, state: 'decided', word: 'WATCH', score: 0.7, model: { id: 1, name: 'm', version: 'v1' },
      evidence_status: 'unvalidated', outcome: null, actionable: false, label: 'The Brain assessment.', age_sessions: 0, stale: false, ...over,
    }) as never

  const detail = (b: unknown) =>
    ({
      identity: { security_id: 7, symbol: 'KEI', name: 'KEI', status: 'active' },
      context: { state: 'fresh', latest_bar_date: '2026-12-04', latest_close: 1, latest_closed_session: '2026-12-04', source: 'candles' },
      horizons: { '5': { horizon_days: 5, research_only: true, status: 'no_record', latest: null, record_history: [], score_history: [], brain_history: [], brain_latest: b, outcomes: {}, latest_is_latest_session: false } },
      limitations: [],
    }) as never

  it('the Stock page line says "old result" with the date for a stale assessment', () => {
    const out = html(<IntelDetailView detail={detail(brain({ stale: true }))} />)
    const line = out.split('intel-brain')[1]!.split('</p>')[0]!
    expect(line).toContain('20 Oct · old result')
  })

  it('a live assessment keeps its normal badge', () => {
    const out = html(<IntelDetailView detail={detail(brain())} />)
    const line = out.split('intel-brain')[1]!.split('</p>')[0]!
    expect(line).not.toContain('old result')
  })

  it('the Observatory trace marks a stale assessment as an old result', () => {
    expect(html(<BrainRow b={brain({ stale: true })} />)).toContain('old result')
    expect(html(<BrainRow b={brain()} />)).not.toContain('old result')
  })
})
