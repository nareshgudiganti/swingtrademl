// #325: screens that showed a stored `confidence` as a "score" without checking where it came from. A Brain
// decision shows its number only when `score_source` says it is a model score; a version 1 signal shows its own
// score (a version 1 EXIT stores 1 - score). Scores are "N out of 100", never "N%".
import type React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import type { BrainDecision, BrainRun, DetailedPosition, PlanPick } from '../api/types'
import PositionAttentionCard from '../components/PositionAttentionCard'
import StockDetailModal from '../components/StockDetailModal'
import { PickCard } from '../pages/PlanHome'
import { PositionsTable } from '../pages/Positions'
import PortfolioNew from './pages/PortfolioNew'
import PositionsNew from './pages/Positions'
import { scanScoreLine } from './pages/Records'
import { scoreOutOf100 } from './scoreText'

const text = (html: string) =>
  html.replace(/<!-- -->/g, '').replace(/<[^>]+>/g, ' ').replace(/&#x27;|&apos;/g, "'").replace(/\s+/g, ' ')

const wrap = (el: React.ReactElement, setup?: (c: QueryClient) => void, path = '/') => {
  const c = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  setup?.(c)
  return renderToString(
    <QueryClientProvider client={c}>
      <MemoryRouter initialEntries={[path]}>{el}</MemoryRouter>
    </QueryClientProvider>,
  )
}

const holding = (over: Partial<BrainDecision> = {}): BrainDecision =>
  ({
    id: 1, run_id: 'r1', symbol: 'INFY', kind: 'holding', word: 'HOLD', reasons: ['r'], entry_low: null,
    entry_high: null, target: null, stop: null, qty: 1, horizon_days: 15, confidence: 0.72, honest_score: null,
    evidence_text: null, downgraded_from: null, downgrade_reason: null, overruled_word: null, overrule_reason: null,
    overruled_by: null, overruled_at: null, ...over,
  }) as BrainDecision

const runOf = (d: BrainDecision) =>
  ({
    run_id: 'r1', kind: 'nightly', as_of: '2026-12-01', live: true, ms: 1, error: null, counts: {}, status: 'done',
    started_at: '2026-12-01T10:20:00Z', banner: { mode: 'NORMAL', headline: null }, book: 'bot', modules: {},
    quality: { overall: null, stale: [] }, sectors: [], situations: [], portfolio: {}, decisions: [d],
  }) as unknown as BrainRun

const position = (over: Partial<DetailedPosition> = {}): DetailedPosition =>
  ({
    id: 5, symbol: 'INFY', name: 'Infosys', quantity: 1, entry_price: 100, current_price: 105, current_value: 105,
    unrealized_pnl: 5, unrealized_pnl_pct: 0.05, day_pnl: 1, stop_loss: 96, take_profit: 108, entry_at: '2026-11-20',
    holding_days: 5, horizon_days: 15, strategy_id: 1, strategy_name: 'ml_swing', cap_tier: 'large',
    entry_confidence: 0.7, last_confidence: 0.65, action_code: 'hold', action_label: 'Still bullish',
    has_price: true, ...over,
  }) as unknown as DetailedPosition

describe('scoreOutOf100', () => {
  it('writes the score as N out of 100 and a dash when there is none', () => {
    expect(scoreOutOf100(0.846)).toBe('85 out of 100')
    expect(scoreOutOf100(null)).toBe('—')
  })
})

describe('StockDetailModal', () => {
  const detail = { symbol: 'INFY', tone: 'buy' as const, actionLabel: 'BUY', price: 100, confidence: 0.84 }
  it('shows "Model score 84 out of 100", not a % confidence', () => {
    const t = text(wrap(<StockDetailModal detail={detail} onClose={() => {}} />))
    expect(t).toContain('Model score')
    expect(t).toContain('84 out of 100')
    expect(t).not.toContain('84%')
    expect(t).not.toContain('Confidence')
  })
  it('shows no score row when there is no score', () => {
    expect(text(wrap(<StockDetailModal detail={{ ...detail, confidence: null }} onClose={() => {}} />))).not.toContain('Model score')
  })
})

describe('PlanHome pick card', () => {
  const pick = { symbol: 'TCS', name: 'TCS', cap_tier: 'large', strategy_name: 'ml_swing', price: 100, confidence: 0.77,
    stop_loss: 96, take_profit: 108, horizon_days: 15, reason: null, generated_at: '2026-12-01T10:00:00Z' } as PlanPick
  it('shows the score out of 100 under "Model score"', () => {
    const t = text(wrap(<PickCard pick={pick} />))
    expect(t).toContain('Model score')
    expect(t).toContain('77 out of 100')
    expect(t).not.toContain('77%')
    expect(t).not.toContain('How sure')
  })
})

describe('classic position screens', () => {
  it('table shows entry and latest score out of 100', () => {
    const t = text(wrap(<PositionsTable rows={[position()]} onSelectDetail={() => {}} sellBusy={false} sellLabel="Sell" emptyLabel="none" />))
    expect(t).toContain('70 out of 100 → 65 out of 100')
    expect(t).not.toContain('70%')
  })
  it('table shows no entry/latest score for a brain-owned position (not the same kind of number)', () => {
    const t = text(wrap(<PositionsTable rows={[position({ score_from_trail: true })]} onSelectDetail={() => {}} sellBusy={false} sellLabel="Sell" emptyLabel="none" />))
    expect(t).not.toContain('out of 100')
  })
  it('attention card says "Model score then → now" out of 100, and hides it for a brain-owned position', () => {
    const card = (p: DetailedPosition) => text(wrap(<PositionAttentionCard position={p} book="bot" onOpen={() => {}} />))
    expect(card(position())).toContain('70 out of 100 → 65 out of 100')
    expect(card(position({ score_from_trail: true }))).not.toContain('out of 100')
  })
})

describe('Records version 1 pick details (scanScoreLine)', () => {
  it('reads the stock own score of an EXIT row, not 1 - score', () => {
    expect(scanScoreLine({ confidence: 0.7, model_score: 0.3 })).toContain('Model score 30')
  })
  it('keeps a BUY confidence when no model_score is sent', () => {
    expect(scanScoreLine({ confidence: 0.84 })).toContain('Model score 84')
  })
})

describe('new-look Positions (Brain decision)', () => {
  const page = (d: BrainDecision) =>
    text(wrap(<PositionsNew />, (c) => { c.setQueryData(['brainLatest', 'nightly'], runOf(d)); c.setQueryData(['positions'], []); c.setQueryData(['status'], {}) }, '/trademind/positions/INFY'))
  it('shows the model score when score_source is "model"', () => {
    expect(page(holding({ score_source: 'model' }))).toContain('Model score 72')
  })
  it('shows no score when score_source is empty', () => {
    expect(page(holding({ score_source: null }))).not.toContain('Model score')
  })
})

describe('new-look Portfolio held card (score is the server ledger value only)', () => {
  const page = (d: BrainDecision, over: Record<string, unknown> = {}) =>
    text(wrap(<PortfolioNew />, (c) => { c.setQueryData(['brainLatest', 'nightly'], runOf(d)); c.setQueryData(['positions'], [position({ entry_confidence: null, last_confidence: null, ...over })]) }))
  it("never borrows the brain's last-run score when the ledger has none", () => {
    const t = page(holding({ score_source: 'model' }))
    expect(t).not.toContain('72 today')
    expect(t).toContain('Score not available')
  })
  it("shows the server's score_now", () => {
    expect(page(holding({ score_source: null }), { score_now: 0.66 })).toContain('66')
  })
})
