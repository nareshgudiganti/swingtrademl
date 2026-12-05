import { describe, expect, it } from 'vitest'
import { renderToString } from 'react-dom/server'

import type { BrainDecision, BrainRun } from '../api/types'
import { CaseAnalysis, caseFigures, evidenceFigures, ModelEvidence } from './CaseAnalysis'
import { ACTIONABLE } from './recommendationFixtures'

const dec = (over: Partial<BrainDecision> = {}): BrainDecision =>
  ({
    id: 1, run_id: 'r', symbol: 'ABC', kind: 'idea', recommendation: ACTIONABLE, word: 'TRADE', reasons: [], entry_low: 98, entry_high: 102,
    target: 108, stop: 96, qty: 0, horizon_days: 15, confidence: 0.83, honest_score: null, evidence_text: null,
    downgraded_from: null, downgrade_reason: null, overruled_word: null, overrule_reason: null, overruled_by: null,
    overruled_at: null, what_would_change: [], ...over,
  }) as BrainDecision

const run = (ds: BrainDecision[], mode = 'NORMAL') =>
  ({ run_id: 'r', banner: { mode, headline: '' }, decisions: ds }) as unknown as BrainRun

describe('the AI’s case', () => {
  it('draws the plan from the stored entry, target and stop, and says how far the score is from the buy level', () => {
    const d = dec({ confidence: 0.83, honest_score: { track_record: { enough_evidence: true, n: 20, hit_rate: 0.35 } } as never })
    const f = caseFigures(d, run([d]))
    expect(f.score).toBe(83)
    expect(f.entry).toBe(100)
    expect(f.scenarios.map((s) => [s.label, Math.round(s.pct)])).toEqual([['Plan target', 8], ['Plan: sell half', 5], ['Plan stop', -4]])
    expect(f.rewardToRisk).toBe(2)
    expect(f.record).toEqual({ n: 20, hits: 7 })
  })

  it('a BUY shows all four charts with the research note; no chance of profit is claimed', () => {
    const d = dec()
    const html = renderToString(<CaseAnalysis decision={d} run={run([d])} />)
    for (const id of ['case-score', 'case-scenarios', 'case-record', 'case-risks']) expect(html).toContain(`data-testid="${id}"`)
    expect(html).toContain('Why the AI says BUY')
    expect(html).toContain('not investment advice')
    expect(html).not.toMatch(/\d+%\s*chance/i)
    expect(html).toContain('Not enough similar past cases')
  })

  it('says once that the Brain and the classic bot use different buy levels (#616 M10)', () => {
    const d = dec()
    const html = renderToString(<CaseAnalysis decision={d} run={run([d])} />)
    expect(html).toContain('data-testid="case-level-note"')
    expect(html).toContain('The Brain and the classic bot use different buy levels')
  })

  it('says why there is no score when the backend recorded a reason (#618)', () => {
    const d = dec({ confidence: null, no_score_reason: { code: 'stale_bar', text: 'The latest daily prices are out of date.' } })
    const html = renderToString(<CaseAnalysis decision={d} run={run([d])} />)
    expect(html).toContain('No score was stored for this stock.')
    expect(html).toContain('data-testid="no-score-reason"')
    expect(html).toContain('The latest daily prices are out of date.')
    const bare = renderToString(<CaseAnalysis decision={dec({ confidence: null })} run={run([d])} />)
    expect(bare).not.toContain('no-score-reason')
  })

  it('a WATCH says what would have to change, in the same four-card layout', () => {
    const d = dec({ word: 'WATCH', what_would_change: [{ key: 'k', text: 'More room would need to open up.' }] })
    const html = renderToString(<CaseAnalysis decision={d} run={run([d], 'DEFENSIVE')} />)
    expect(html).toContain('Why the AI says WATCH, not BUY')
    expect(html).toContain('What would have to change')
    expect(html).toContain('More room would need to open up.')
    expect(html).toContain('Plan levels, not a forecast')
  })

  it('shows nothing for a holding', () => {
    const d = dec({ kind: 'holding', word: 'HOLD' })
    expect(renderToString(<CaseAnalysis decision={d} run={run([d])} />)).toBe('')
  })

  it('model evidence quotes only the stored record, with its period and its spread, and no chance of profit', () => {
    const d = dec({
      honest_score: {
        status: 'measured', rule: '+8% target before the -4% stop, within 15 trading days',
        period: { from: '2024-01-15', to: '2026-06-30' },
        track_record: { enough_evidence: true, hit_rate: 0.14, n: 1250, windows: 9, lowest_window: 0.06, highest_window: 0.22 },
      } as never,
    })
    expect(evidenceFigures(d)).toMatchObject({ kind: 'record', hitPct: 14, n: 1250, lowPct: 6, highPct: 22, period: 'Jan 2024 to Jun 2026' })
    const html = renderToString(<ModelEvidence decision={d} />).replace(/<!-- -->/g, '')
    expect(html).toContain('14 in 100 reached the goal')
    expect(html).toContain('between 6 and 22 in 100')
    expect(html).toContain('Past results do not guarantee')
    expect(html).not.toMatch(/\d+%\s*chance/i)
  })

  it('model evidence says so, instead of guessing, when the score was not measured or there is none', () => {
    const none = dec({ honest_score: { status: 'not_measured' } as never })
    expect(evidenceFigures(none).kind).toBe('none')
    expect(renderToString(<ModelEvidence decision={none} />)).toContain('has not been measured')
    expect(evidenceFigures(dec({ honest_score: null })).kind).toBe('none')
    // #377: the model behind the score could not be confirmed, so no hit rate, even if one came along
    const unverified = dec({
      honest_score: {
        status: 'unverified',
        note: 'We could not confirm which model produced this score, so no measured hit rate is shown.',
        track_record: { enough_evidence: true, n: 500, hit_rate: 0.4 },
      },
    })
    expect(evidenceFigures(unverified)).toEqual({ kind: 'none', text: expect.stringContaining('could not confirm') })
    expect(renderToString(<ModelEvidence decision={dec({ kind: 'holding', word: 'HOLD' })} />)).toBe('')
  })
})
