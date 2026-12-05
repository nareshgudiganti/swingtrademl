import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import type { GrowwHoldingHistory } from '../api/types'
import { GrowwHoldingHistoryView } from './GrowwHoldingHistory'

const holding = {
  item_id: 1,
  symbol: 'TCS',
  isin: 'INE1',
  start_date: '2026-12-01',
  start_known: true,
  held: true,
  recommendation: { brain_decision_id: null, signal_id: null, state: null },
}
const model = (score: number, version: string, h: number | null) => ({
  score,
  name: 'm5',
  version,
  horizon_days: h,
  source: 'daily_marks' as const,
})
const base: GrowwHoldingHistory = {
  holding,
  instrument: { id: 5, symbol: 'TCS', name: 'TCS' },
  analysis_available: true,
  coverage_start: '2026-12-01',
  latest: null,
  sessions: [
    { session_date: '2026-12-01', plan_day: 1, missing: false, brain: { word: 'HOLD', market_mode: null },
      model: model(70, 'm5:v1', 5), delta: null, new_segment: false, action: { text: 'Keep it', reason: 'steady' } },
    { session_date: '2026-12-02', plan_day: 2, missing: true, brain: null, model: null, delta: null,
      new_segment: false, action: null },
    { session_date: '2026-12-03', plan_day: 3, missing: false, brain: { word: 'MONITOR', market_mode: null },
      model: model(55, 'm5:v2', 10), delta: null, new_segment: true, action: { text: 'Keep it, watch closely', reason: 'score fell' } },
  ],
}

describe('GrowwHoldingHistoryView', () => {
  it('shows day, brain word, model version and horizon, a missing day and the coverage start', () => {
    const html = renderToString(<GrowwHoldingHistoryView data={base} />)
    expect(html).toContain('Day 1')
    expect(html).toContain('70% (m5:v1, 5-day model)')
    expect(html).toContain('Nothing was saved for this day.')
    expect(html).toContain('New model: no change shown')
    expect(html).toContain('score fell')
    expect(html).toContain('Saved scores start on')
  })
  it('says analysis is unavailable for an unmatched holding', () => {
    const html = renderToString(
      <GrowwHoldingHistoryView data={{ ...base, instrument: null, analysis_available: false, sessions: [] }} />,
    )
    expect(html).toContain('Analysis unavailable')
  })
  it('renders nothing when there is no Groww holding', () => {
    expect(renderToString(<GrowwHoldingHistoryView data={{ ...base, holding: null }} />)).toBe('')
  })
})
