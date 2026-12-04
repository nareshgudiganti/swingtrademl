// #325 M1b: the classic Scan results pop-up shows the model score, never an EXIT's inverted confidence.
import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import type { TrackRecordSignal } from '../api/types'
import { SignalDetail } from './ScanResults'

function row(over: Partial<TrackRecordSignal>): TrackRecordSignal {
  return {
    signal_id: 1,
    symbol: 'AAA',
    name: null,
    cap_tier: 'large',
    strategy_name: 'ml_main',
    mode: 'paper',
    generated_at: '2026-11-03T10:00:00Z',
    age_days: 3,
    price: 100,
    stop_loss: 96,
    take_profit: 108,
    current_price: null,
    confidence: 0.84,
    outcome: null,
    outcome_pct: null,
    outcome_at: null,
    was_executed: false,
    reason: null,
    trade_net_pnl: null,
    trade_return_pct: null,
    ...over,
  }
}

const html = (r: TrackRecordSignal) => renderToString(<SignalDetail row={r} />).replace(/<!-- -->/g, '')

describe('Scan results pop-up score (#325 M1b)', () => {
  it('shows 30 for an EXIT row stored with confidence 0.7 and score 0.3, not 70', () => {
    const out = html(row({ confidence: 0.7, model_score: 0.3 }))
    expect(out).toContain('30 (a ranking number, not a chance of profit)')
    expect(out).not.toContain('70')
    expect(out).not.toContain('%')
  })

  it('keeps a row without a stored score (brain signal, older row) on its confidence', () => {
    expect(html(row({ confidence: 0.84, model_score: null }))).toContain('84 (a ranking number')
    expect(html(row({ confidence: 0.84 }))).toContain('84 (a ranking number')
  })

  it('shows a dash when there is no score at all', () => {
    expect(html(row({ confidence: null }))).toContain('Model score:</strong> —')
  })
})
