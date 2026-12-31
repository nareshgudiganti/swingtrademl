// #727 review: no surface may announce, count or size a buy for an idea the server does not call actionable.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactElement } from 'react'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import type { BrainApproval, BrainDecision, BrainRun, TrackRecordSignal } from '../api/types'
import { BrainApprovalsCard } from '../components/BrainGoLive'
import { DecisionDetail, DecisionRow } from '../pages/Brain'
import { SignalDetail } from '../pages/ScanResults'
import { ideaChange } from './changes'
import { discoverCounts, filterIdeas, whereItStopped } from './discoverRules'
import { noTradeReason } from './emptyReasons'
import { ApprovalItem } from './pages/GoLive'
import { reportWord, sharedScoreHorizon } from './pages/IdeaReports'
import { isResearchSignal } from './recommendation'
import { ACTIONABLE, EXPERIMENT } from './recommendationFixtures'
import { wordMove } from './savedScreens'
import { stepDetail } from './stepDetails'
import { StockHeader } from './stockParts'
import { todayHeadline } from './today/answerRules'
import { waitingItems } from './today/NeedsYou'
import { ideaCounts } from './today/TodayIdeas'
import { isCloseToTrade, waitingFor } from './watchlistRules'

const text = (html: string) => html.replace(/<!-- -->/g, '').replace(/<[^>]+>/g, ' ').replace(/&#x27;/g, "'").replace(/\s+/g, ' ')

const dec = (over: Partial<BrainDecision> = {}): BrainDecision =>
  ({
    id: 1, run_id: 'r1', symbol: 'INFY', kind: 'idea', word: 'TRADE', reasons: ['Trend is up'], entry_low: 100, entry_high: 102,
    target: 108, stop: 96, qty: 7, horizon_days: 15, plan_horizon_days: 15, prediction_horizon_days: 5, confidence: 0.7,
    evidence_text: null, downgraded_from: null, downgrade_reason: null, overruled_word: null, overruled_by: null,
    overrule_reason: null, overruled_at: null, recommendation: ACTIONABLE, ...over,
  }) as BrainDecision
const experiment = (over: Partial<BrainDecision> = {}) => dec({ recommendation: EXPERIMENT, ...over })
const noRec = () => {
  const d = dec()
  delete d.recommendation
  return d
}
const run = (decisions: BrainDecision[]) =>
  ({ banner: { mode: 'NORMAL' }, quality: { overall: null, stale: [] }, situations: [], decisions }) as unknown as BrainRun

describe('B2: Today counts only actionable ideas', () => {
  it('experiments and ideas with no recommendation field are not new buys', () => {
    const counts = ideaCounts(run([experiment(), noRec()]))
    expect(counts.TRADE).toBe(0)
    expect(todayHeadline('NORMAL', counts, 0, '2026-12-09T10:20:00Z')).toBe('No new trades today.')
    expect(ideaCounts(run([dec(), experiment()])).TRADE).toBe(1)
  })
  it('the empty reason does not claim nothing passed when experiments did', () => {
    expect(noTradeReason({ mode: 'NORMAL' } as BrainRun['banner'], 2, 0, 1)).toMatch(/research experiment/)
  })
})

describe('S1: lists, steps and watchlist never say BUY for an experiment', () => {
  it('Discover and Opportunities counts and filter leave experiments out of BUY', () => {
    const ideas = [dec({ id: 1, symbol: 'A' }), experiment({ id: 2, symbol: 'B' })]
    expect(discoverCounts(ideas).TRADE).toBe(1)
    expect(discoverCounts(ideas).ALL).toBe(2)
    expect(filterIdeas(ideas, { filter: 'TRADE' }).map((d) => d.symbol)).toEqual(['A'])
    expect(whereItStopped(experiment()).label).toBe('Research only')
    expect(whereItStopped(dec()).label).toBe('Passed')
  })
  it('the decision step and watchlist', () => {
    const said = (d: BrainDecision) => stepDetail(d, run([d]), 6).bullets.map((b) => b.text).join(' ')
    expect(said(experiment())).not.toContain('says BUY')
    expect(said(experiment())).toContain('not a recommendation')
    expect(said(dec())).toContain('The brain says BUY.')
    expect(isCloseToTrade(experiment())).toBe(false)
    expect(isCloseToTrade(noRec())).toBe(false)
    expect(isCloseToTrade(dec())).toBe(true)
    expect(waitingFor(experiment())).not.toContain('it is a BUY')
  })
  it('what-changed lines', () => {
    const side = { word: 'TRADE', rank: 1, rank_of: 3 }
    const move = wordMove({ symbol: 'A', before: { word: 'WAIT', rank: 2, rank_of: 3 }, now: { ...side, recommendation: EXPERIMENT }, rank: 1, rank_of: 3 } as never)
    expect(move).toBe('WAIT → EXPERIMENT')
    const c = ideaChange({ symbol: 'A', held_now: false, before: null, now: { ...side, reasons: [], recommendation: EXPERIMENT } as never })
    expect(c.wordNow).toBe('EXPERIMENT')
  })
  it('idea report words', () => {
    expect(reportWord('TRADE', EXPERIMENT)).toBe('Research')
    expect(reportWord('TRADE', undefined)).toBe('Research')
    expect(reportWord('TRADE', ACTIONABLE)).toBe('Buy')
    expect(reportWord('WATCH', EXPERIMENT)).toBe('Watch')
  })
  it('M4: the report flags take the rows’ score horizon only when they agree', () => {
    expect(sharedScoreHorizon([{ prediction_horizon_days: 5 }, { prediction_horizon_days: 5 }])).toBe(5)
    expect(sharedScoreHorizon([{ prediction_horizon_days: 5 }, { prediction_horizon_days: 15 }])).toBeNull()
    expect(sharedScoreHorizon([{ prediction_horizon_days: 5 }, {}])).toBeNull()
    expect(sharedScoreHorizon([])).toBeNull()
  })
})

describe('S1: stored signals', () => {
  const sig = (over: object) => ({ strategy_name: 'TradeMind brain', symbol: 'INFY', mode: 'paper', confidence: null, reason: 'r', was_executed: false, ...over }) as unknown as TrackRecordSignal
  it('only Brain signals are gated', () => {
    expect(isResearchSignal(sig({ recommendation: EXPERIMENT }))).toBe(true)
    expect(isResearchSignal(sig({}))).toBe(true)
    expect(isResearchSignal(sig({ recommendation: ACTIONABLE }))).toBe(false)
    expect(isResearchSignal(sig({ strategy_name: 'ml_swing_main', recommendation: null }))).toBe(false)
    expect(isResearchSignal(sig({ strategy_name: 'ml_swing_main' }))).toBe(false)
  })
  it('the signal detail says so', () => {
    expect(text(renderToString(<SignalDetail row={sig({ recommendation: EXPERIMENT })} />))).toContain('Research experiment')
  })
})

describe('B3: Brain console shows no size or buy line for an experiment, owner included', () => {
  const noop = () => {}
  const page = (el: ReactElement) =>
    text(renderToString(<QueryClientProvider client={new QueryClient()}><MemoryRouter>{el}</MemoryRouter></QueryClientProvider>))
  it('the row', () => {
    const row = (d: BrainDecision) => page(<table><tbody><DecisionRow d={d} onOpen={noop} /></tbody></table>)
    expect(row(experiment())).not.toMatch(/shares near|7 shares|TRADE/)
    expect(row(experiment())).toContain('plan target')
    expect(row(dec())).toContain('7 shares near')
  })
  it('the detail', () => {
    const detail = (d: BrainDecision) => page(<DecisionDetail decision={d} trace={undefined} onOverruled={noop} />)
    const t = detail(experiment())
    expect(t).not.toMatch(/Shares|Buy around|A planned buy/)
    expect(t).toContain('Plan target')
    expect(detail(dec())).toContain('Buy around')
  })
})

describe('Nit: the stock header gives the real reason', () => {
  it('does not say "The brain says TRADE, so there is no Buy"', () => {
    const t = text(renderToString(<QueryClientProvider client={new QueryClient()}><MemoryRouter><StockHeader decision={experiment()} change={null} withBuy /></MemoryRouter></QueryClientProvider>))
    expect(t).not.toContain('The brain says TRADE')
  })
})

describe('B3/S1/M6: approvals', () => {
  const approval = (over: object = {}) =>
    ({ id: 1, symbol: 'INFY', price: 100, stop_loss: 96, take_profit: 108, suggested_qty: 7, reason: 'r', status: 'pending', status_plain: 'Waiting', recommendation: ACTIONABLE, ...over }) as unknown as BrainApproval
  const classic = (a: BrainApproval) => {
    const client = new QueryClient()
    client.setQueryData(['brainStage'], { stage: 'approval' })
    client.setQueryData(['brainApprovals'], [a])
    return text(renderToString(<QueryClientProvider client={client}><BrainApprovalsCard /></QueryClientProvider>))
  }
  const modern = (a: BrainApproval) => text(renderToString(<ApprovalItem a={a} canDecide onApprove={() => {}} onReject={() => {}} />))
  for (const [name, draw] of [['classic', classic], ['new', modern]] as const) {
    it(`${name}: no Approve and no share count unless actionable`, () => {
      for (const a of [approval({ recommendation: EXPERIMENT }), approval({ recommendation: undefined })]) {
        expect(draw(a)).not.toMatch(/Approve(?!d)\s*Reject|about 7 shares/)
        expect(draw(a)).toContain('not a recommendation')
        expect(draw(a)).toContain('Reject')
      }
      expect(draw(approval())).toContain('about 7 shares')
      expect(draw(approval())).toMatch(/Approve\s+Reject/)
      expect(draw(approval())).toContain('Plan stop')
      expect(draw(approval())).toContain('Plan target')
    })
  }
  it('experiments are not "waiting for your OK"', () => {
    expect(waitingItems([approval({ recommendation: EXPERIMENT }), approval()], []).approvals).toHaveLength(1)
  })
})
