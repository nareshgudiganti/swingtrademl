// #727: the "research experiment" label follows `status`; buy actions and sizes follow `actionable`.
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import type { BrainDecision, IdeaRecommendation } from '../api/types'
import IdeaCard from './beginner/IdeaCard'
import { EXPERIMENT_LABEL, isActionable, isExperiment } from './recommendation'
import { ACTIONABLE, EXPERIMENT } from './recommendationFixtures'

const VALIDATED_WATCH: IdeaRecommendation = { ...ACTIONABLE, actionable: false }
const dec = (rec: IdeaRecommendation | undefined) =>
  ({
    id: 1, run_id: 'r1', symbol: 'INFY', kind: 'idea', word: 'WATCH', reasons: ['Trend is up'], entry_low: 100, entry_high: 102,
    target: 108, stop: 96, qty: 7, horizon_days: 15, confidence: 0.7, evidence_text: null, downgraded_from: null,
    downgrade_reason: null, overruled_word: null, overruled_by: null, overrule_reason: null, overruled_at: null,
    recommendation: rec,
  }) as BrainDecision
const card = (d: BrainDecision) =>
  renderToString(<MemoryRouter><IdeaCard decision={d} actions={<button>Paper buy</button>} /></MemoryRouter>)

describe('experiment label vs buy action', () => {
  it('a validated WATCH idea is not labelled an experiment and offers no buy', () => {
    const d = dec(VALIDATED_WATCH)
    expect(isExperiment(d)).toBe(false)
    expect(isActionable(d)).toBe(false)
    const html = card(d)
    expect(html).not.toContain(EXPERIMENT_LABEL)
    expect(html).not.toContain('Paper buy')
    expect(html).not.toContain('Shares')
  })
  it('a research experiment, or no recommendation field, is still labelled', () => {
    for (const rec of [EXPERIMENT, undefined]) {
      expect(isExperiment(dec(rec))).toBe(true)
      expect(card(dec(rec))).toContain(EXPERIMENT_LABEL)
    }
  })
})
