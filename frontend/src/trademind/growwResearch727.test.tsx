// #697 / #727 M3: a Groww link to a research experiment is never worded as following a recommendation.
import { readFileSync } from 'node:fs'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import type { GrowwHoldingHistory, GrowwReportTrade, WatchTrackerItem } from '../api/types'
import { GrowwHoldingHistoryView } from './GrowwHoldingHistory'
import { GrowwHoldingsSimple, HoldingPopup } from './GrowwHoldingsSimple'
import { TradeRow } from './GrowwReports'
import { linkText } from './growwTradeRules'

const LABEL = 'Research experiment, not a recommendation'
const research = { research_experiment: true, research_label: LABEL }
const wrap = (el: React.ReactElement) =>
  renderToString(<QueryClientProvider client={new QueryClient()}><MemoryRouter>{el}</MemoryRouter></QueryClientProvider>)

const item = (over: Partial<WatchTrackerItem>) =>
  ({ symbol: 'TCS', name: 'TCS Ltd', quantity: 10, buy_price: 500, last_price: 520, profit_amount: 200, return_pct: 4,
    bought_on: '2026-11-24', score_today: 80, score_delta: 0, source: 'groww', held_state: 'held', rec_state: 'followed',
    ...over }) as WatchTrackerItem

describe('Groww links to research experiments', () => {
  it('trade activity never says the advice was followed', () => {
    expect(linkText({ state: 'linked', reason: null, text: null, ...research })).toEqual({ label: LABEL, reason: null })
    expect(linkText({ state: 'linked', reason: null, text: null }).label).toBe("Followed the app's advice")
  })
  it('the holdings view and popup show the label and keep the portfolio facts', () => {
    const k = item(research)
    const data = { as_of: '2026-12-04', horizon_days: 15, items: [k] } as never
    for (const html of [wrap(<GrowwHoldingsSimple data={data} />), wrap(<HoldingPopup k={k} onClose={() => {}} />)]) {
      expect(html).toContain(LABEL)
      expect(html).toContain('TCS')
    }
    expect(wrap(<HoldingPopup k={item({})} onClose={() => {}} />)).not.toContain(LABEL)
  })
  it('score history shows the label', () => {
    const data = { holding: { symbol: 'TCS', start_date: '2026-12-01', start_known: true,
      recommendation: { brain_decision_id: 1, signal_id: null, state: 'followed', ...research } },
      analysis_available: false, sessions: [] } as unknown as GrowwHoldingHistory
    expect(renderToString(<GrowwHoldingHistoryView data={data} />)).toContain(LABEL)
  })
  it('a report sale shows the label', () => {
    const t = { key: 'k', symbol: 'TCS', source: 'groww_fill', link_state: 'linked', status: 'pending', sold_on: '2026-12-01',
      quantity: 1, sell_price: 10, fills: [], slices: [], charges: null, ...research } as unknown as GrowwReportTrade
    expect(wrap(<table><tbody><TradeRow t={t} /></tbody></table>)).toContain(LABEL)
  })
  it('no intro or filter hint says the buy followed the app’s advice', () => {
    for (const f of ['pages/GrowwTracker.tsx', 'GrowwReports.tsx']) {
      expect(readFileSync(new URL(f, import.meta.url), 'utf8'), f).not.toMatch(/after the app’s (advice|recommendation)/)
    }
  })
})
