import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import type { BrainDecision } from '../../api/types'
import IdeaCard from './IdeaCard'
import MoneyAtStake from './MoneyAtStake'
import type { MoneyAtStakeData } from './types'
import { ACTIONABLE } from '../recommendationFixtures'

const decision = (over: Partial<BrainDecision> = {}): BrainDecision => ({
  id: 1,
  run_id: 'r1',
  symbol: 'INFY',
  kind: 'idea', recommendation: ACTIONABLE,
  word: 'TRADE',
  reasons: ['Trend is up', 'Volume is healthy'],
  entry_low: 1500,
  entry_high: 1520,
  target: 1640,
  stop: 1450,
  qty: 10,
  horizon_days: 15,
  confidence: 0.72,
  honest_score: null,
  evidence_text: null,
  downgraded_from: null,
  downgrade_reason: null,
  overruled_word: null,
  overruled_by: null,
  overrule_reason: null,
  overruled_at: null,
  ...over,
})

const money: MoneyAtStakeData = {
  available: true,
  why: null,
  invested: 15100,
  loss_if_stop: 612.5,
  gain_if_target: 1050,
  gain_if_half_out: 900,
  charges_round_trip: 40,
}

const html = (d: BrainDecision, m?: MoneyAtStakeData) => renderToString(<IdeaCard decision={d} money={m} />)

describe('IdeaCard', () => {
  it('offers one-tap "Save to my watchlist" on an idea, not on a holding', () => {
    expect(html(decision({}))).toContain('Save to my watchlist')
    expect(html(decision({ kind: 'holding', word: 'HOLD' } as Partial<BrainDecision>))).not.toContain('Save to my watchlist')
  })
  it('shows the score only when score_source says it is a model score (#325 M3)', () => {
    const strip = (x: string) => x.replace(/<!-- -->/g, '')
    expect(strip(html(decision({ confidence: 0.72, score_source: 'model' })))).toContain('Model score 72')
    const none = strip(html(decision({ confidence: 0.4, score_source: null })))
    expect(none).toContain('the model gave no score for this stock')
    expect(none).not.toContain('Model score 40')
    expect(strip(html(decision({ confidence: 0.72 })))).toContain('Model score 72')
  })
  it('names the recorded reason when there is no score (#618), and keeps the old wording without one', () => {
    const strip = (x: string) => x.replace(/<!-- -->/g, '')
    const reason = { code: 'too_little_history', text: 'Not enough price history yet.' }
    const out = strip(html(decision({ confidence: null, no_score_reason: reason })))
    expect(out).toContain('Model score: Not available — Not enough price history yet.')
    expect(out).not.toContain('the model gave no score for this stock')
    expect(strip(html(decision({ confidence: null })))).toContain('the model gave no score for this stock')
  })
  it('TRADE with shares shows rupees at stake and the stop loss line', () => {
    const out = html(decision(), money)
    expect(out).toContain('₹ at stake')
    expect(out).toContain('If the plan stop is reached you lose about ₹612.50')
  })
  it('WATCH with 0 shares shows no rupee line and no buy zone', () => {
    const out = html(decision({ word: 'WATCH', qty: 0 }), money)
    expect(out).not.toContain('₹ at stake')
    expect(out).not.toContain('If the stop is hit')
    expect(out).not.toContain('Buy zone')
    expect(out).toContain('No buy plan — the brain says WATCH')
  })
  it('an owner overrule wins: no TRADE pill, no buy zone, no rupees', () => {
    const out = html(
      decision({ overruled_word: 'AVOID', overrule_reason: 'Too risky this week' }),
      money,
    )
    expect(out).toContain('AVOID')
    expect(out).toContain('You overruled the brain to AVOID: Too risky this week')
    expect(out).toContain('No buy plan — the brain says AVOID')
    expect(out).not.toContain('Buy zone')
    expect(out).not.toContain('₹ at stake')
    expect(out).not.toContain('Shares allowed')
  })
  it('AVOID with shares still shows no buy zone or rupees', () => {
    const out = html(decision({ word: 'AVOID' }), money)
    expect(out).not.toContain('Buy zone')
    expect(out).not.toContain('₹ at stake')
  })
  it('names the risk rule when the reasons contain one', () => {
    const out = html(decision({ qty: 0, reasons: ['Risk rule: sector limit reached', 'x'] }))
    expect(out).toContain('No shares allowed: Risk rule: sector limit reached')
  })
  it('missing stop shows Not available', () => {
    const out = html(decision({ stop: null }), { available: false, why: 'plan incomplete' })
    expect(out).toContain('Not available')
    expect(out).toContain('plan incomplete')
  })
  it('never says probability and never shows the raw score as a %', () => {
    const out = html(decision())
    expect(out.toLowerCase()).not.toContain('probability')
    expect(out).toContain('Model score 72 (a ranking number, not a chance of profit)')
    expect(out).toContain("A ranking among today&#x27;s ideas, not a chance of making money.")
    expect(out).not.toMatch(/72\s*%/)
    expect(out).not.toMatch(/~\d+%/)
  })
  it('shows a % chance only through a calibrated honest_score', () => {
    const out = html(decision({ honest_score: { status: 'measured', honest_chance: 0.31 } }))
    expect(out).toContain('~31%')
    const m06 = html(decision({ honest_score: { status: 'calibrated', honest_chance: 0.4 } }))
    expect(m06).toContain('~40%')
  })
  it('missing confidence shows Not available', () => {
    expect(html(decision({ confidence: null }))).toContain('Model score: Not available — the model gave no score')
  })
  it('always says Experimental, unproven and the horizon', () => {
    const out = html(decision({ word: 'WAIT', qty: 0 }))
    expect(out).toContain('Experimental, unproven')
    expect(out).toContain('15 trading days')
    expect(out).toContain('Model status: Experimental, unproven')
  })
  it('renders holding words and events', () => {
    const out = renderToString(
      <IdeaCard
        decision={decision({ kind: 'holding', word: 'HOLD' })}
        events={[
          { symbol: 'INFY', kind: 'results', date: '2026-10-20', trading_days_away: 2, detail: 'q', plain: 'Results in 2 trading days' },
        ]}
      />,
    )
    expect(out).toContain('HOLD')
    expect(out).toContain('Results in 2 trading days')
  })
})

describe('MoneyAtStake', () => {
  it('shows all figures and the after-charges note', () => {
    const out = renderToString(<MoneyAtStake value={money} />)
    expect(out).toContain('₹15,100.00')
    expect(out).toContain('about ₹612.50')
    expect(out).toContain('₹1,050.00')
    expect(out).toContain('₹900.00')
    expect(out).toContain('after charges')
  })
  it('unavailable shows the reason, never a number', () => {
    const out = renderToString(<MoneyAtStake value={{ available: false, why: 'plan incomplete' }} />)
    expect(out).toContain('Not available — plan incomplete')
    expect(out).not.toContain('₹0')
  })
  it('a missing figure is Not available, not 0', () => {
    const out = renderToString(<MoneyAtStake value={{ ...money, loss_if_stop: null }} />)
    expect(out).toContain('Not available')
  })
})
