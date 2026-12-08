import { describe, expect, it } from 'vitest'

import { riskLabelFor, riskLabelForStrategy } from './strategyRisk'

describe('riskLabelForStrategy (#476)', () => {
  it('reads the stop the strategy really uses, not the stored column', () => {
    // ml_swing stored 0.09 (loose) but really applies 0.04 (tight): the label must follow the real stop
    const params = { min_confidence: 0.7 }
    expect(riskLabelForStrategy({ params, effective_stop_loss_pct: 0.04 }).label).toBe('Conservative')
    expect(riskLabelFor({ ...params, stop_loss_pct: 0.09 }).label).toBe('Moderate')
  })

  it('gives no stop signal when the stop is set per decision', () => {
    const params = { stop_loss_pct: 0.02, min_confidence: 0.7 }
    expect(riskLabelForStrategy({ params, effective_stop_loss_pct: null }).label).toBe('Moderate')
  })
})
