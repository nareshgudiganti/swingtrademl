// E-c: one paper position, day by day (forward Journal). Fictional data. A part that is not stored says
// "Not available"; model and Brain scores sit in separate columns; the scores name their own model.
import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import { PositionTrailView } from './PaperPositionTrail'
import { brainWords, evidenceLine, evidenceWords, modelWords, type PositionDay, type PositionHistory } from './paperForwardPositions'

const day = (over: Partial<PositionDay> = {}): PositionDay => ({
  date: '2026-12-02', events: [], mark: { qty: 10, mark: 105, value: 1050, half_done: false, stale: false },
  model: { score: 0.612, source: 'score_ledger', name: 'swing_h5', version: 'v3' },
  brain: { score: 0.77, word: 'WATCH', state: 'decided', model: { id: 1, name: 'swing_classifier', version: 'v2' }, stale: false },
  evidence: { status: 'unvalidated', registry_role: 'prod', research_config_sha256: 'abc', from: 'horizon_record' },
  inputs_complete: true, brain_day: { banner: 'NORMAL', approved_this_stock: false }, ...over,
})
const hist = (days: PositionDay[], over: Partial<PositionHistory> = {}): PositionHistory => ({
  portfolio: 'syn-001', policy: 'model_only', security_id: 7, symbol: 'P0E1', opened_on: '2026-12-01', closed_on: null, state: 'open',
  horizon_days: 5, run_model: { name: 'swing_h5', version: 'v3' }, profile_read: true, days, note: 'Held-back ideas are not positions: they stay in the day\'s Held back table.', ...over,
})
const draw = (h: PositionHistory) => renderToString(<PositionTrailView h={h} />).replace(/<!-- -->/g, '')

describe('one paper position, day by day', () => {
  it('pins the Day column and keeps the table cells narrow so the table fits a laptop screen', () => {
    const out = draw(hist([day()]))
    expect(out).toContain('tm-pos-day')
    expect(out).toContain('tm-pos-cell')
    expect(out).not.toContain('tm-wrap')
  })

  it('shows each day with price, model score and version, Brain score, evidence and the Brain\'s day', () => {
    const out = draw(hist([
      day({ date: '2026-12-01', events: ['bought 10'], brain_day: { banner: 'DEFENSIVE', approved_this_stock: true } }),
      day(),
    ]))
    expect(out).toContain('P0E1 in syn-001')
    expect(out).toContain('bought 10')
    expect(out).toContain('0.612 · swing_h5 v3')
    expect(out).toContain('0.770 · WATCH · swing_classifier v2')
    expect(out).toContain('Not validated · model role prod')
    expect(out).toContain('DEFENSIVE · approved this stock')
    expect(out).toContain('Held-back ideas are not positions')
  })

  it('words a past day\'s current-only evidence in plain English, with no model role', () => {
    const out = draw(hist([day({ evidence: { status: 'not_as_of', registry_role: null, research_config_sha256: null, from: 'horizon_record' } })]))
    expect(out).toContain('Not shown for past days: model evidence is current, not as of this day')
    expect(out).not.toContain('not_as_of')
    expect(out).not.toContain('model role')
  })

  it('says Not available for every part that is not stored, and never fills it in', () => {
    const out = draw(hist([day({ model: null, brain: null, evidence: null, mark: null, inputs_complete: false, brain_day: null })], { profile_read: false }))
    expect(out.match(/Not available/g)!.length).toBeGreaterThanOrEqual(5)
    expect(out).toContain('some inputs were missing that day')
    expect(out).toContain('model and Brain scores are Not available')
  })

  it('says where a score\'s model name came from when the score did not carry one', () => {
    expect(modelWords({ score: 0.5, source: 'score_ledger', name: 'swing_h5', version: 'v3', name_from: 'run' })).toContain('the run’s model')
    expect(modelWords({ score: 0.5, source: 'pick_record', name: null, version: null })).toBe('0.500 · model not recorded (stored with the pick)')
    expect(modelWords(null)).toBe('Not available')
  })

  it('keeps plain words for evidence and old Brain assessments', () => {
    expect(evidenceWords('available')).toBe('Measured evidence on file')
    expect(evidenceWords('something_new')).toBe('something_new')
    expect(evidenceLine(null, null)).toBe('Not available')
    expect(brainWords({ score: null, word: 'WAIT', state: 'decided', model: { id: null, name: null, version: null }, stale: true })).toBe('no score · WAIT (older assessment)')
  })

  it('marks a half-sold or old-priced mark and a finished position', () => {
    const out = draw(hist([day({ mark: { qty: 5, mark: 99, value: 495, half_done: true, stale: true }, events: ['sold 5 (target)'] })], { state: 'finished', closed_on: '2026-12-02' }))
    expect(out).toContain('(half sold)')
    expect(out).toContain('(old price)')
    expect(out).toContain('Sold 2026-12-02')
  })
})
