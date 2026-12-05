// #386 part 1: steps the record used to call "Not recorded" now show what the Brain's saved checks (#261) found.
// A step after the stop stays "not reached" on the chain (the idea stopped earlier); its tag says what the check
// found. Without saved checks nothing changes (brainStepsHonesty.test.ts).
import { describe, expect, it } from 'vitest'

import type { BrainDecision, BrainRun, DecisionCheck } from '../api/types'
import { brainSteps, NOT_RECORDED } from './brainSteps'
import { stepPasses } from './stockParts'

const dec = (reasons: string[], checks: DecisionCheck[] | null): BrainDecision =>
  ({
    id: 1, run_id: 'r1', symbol: 'TESTCO', kind: 'idea', word: 'WATCH', reasons, entry_low: 100, entry_high: 102,
    target: 108, stop: 96, qty: 0, horizon_days: 15, confidence: 0.7, honest_score: null, evidence_text: null,
    downgraded_from: null, downgrade_reason: null, overruled_word: null, overrule_reason: null, overruled_by: null,
    overruled_at: null, checks,
  }) as BrainDecision

const RUN = {
  run_id: 'r1', kind: 'nightly', as_of: '2026-12-03', live: true, banner: { mode: 'NORMAL', headline: null },
  quality: { overall: { fresh: true, issues: [] }, stale: [] }, situations: [],
  decisions: [{ kind: 'idea', confidence: 0.7 }],
} as unknown as BrainRun

const c = (check: string, state: DecisionCheck['state'], required = true): DecisionCheck => ({ check, state, required })
const BELOW_BUY = 'Model score 30% is below the buy level 60%.' // stops at step 5

describe('brain steps from saved checks (#386)', () => {
  it('a step before the stop with a passed check counts as passed', () => {
    // Stop at step 5; step 4 (similar cases) had nothing stored before.
    const plain = brainSteps(dec([BELOW_BUY], null), RUN)
    expect(plain[3]!.state).toBe('none')
    const d = dec([BELOW_BUY], [c('similar_cases', 'PASS', false), c('model_opinion', 'BLOCK')])
    const s = brainSteps(d, RUN)
    expect(s[3]).toMatchObject({ state: 'ok', tag: 'PASSED' })
    expect(stepPasses(d, s)[3]).toBe('yes')
  })

  it('steps after the stop show the check result but stay not reached', () => {
    const d = dec(
      [BELOW_BUY],
      [c('model_opinion', 'BLOCK'), c('risk_gate', 'PASS')],
    )
    const s = brainSteps(d, RUN)
    expect(s[4]).toMatchObject({ state: 'stop', tag: 'Stopped here' })
    expect(s[5]).toMatchObject({ tag: 'PASSED TOO' })
    expect(s[5]!.line).not.toBe(NOT_RECORDED)
    expect(stepPasses(d, s)[5]).toBe('no')
  })

  it('a later step that would also have stopped it is flagged', () => {
    const d = dec([BELOW_BUY], [c('model_opinion', 'BLOCK'), c('risk_gate', 'BLOCK')])
    expect(brainSteps(d, RUN)[5]).toMatchObject({ state: 'warn', tag: 'ALSO FLAGGED' })
  })

  it('a check that could not run says so, never a pass', () => {
    const d = dec([BELOW_BUY], [c('similar_cases', 'UNAVAILABLE', false), c('model_opinion', 'BLOCK')])
    expect(brainSteps(d, RUN)[3]).toMatchObject({ state: 'none', tag: "COULDN'T CHECK" })
  })

  it('a switched-off check says not used', () => {
    const d = dec([BELOW_BUY], [c('similar_cases', 'SKIPPED', false), c('model_opinion', 'BLOCK')])
    expect(brainSteps(d, RUN)[3]).toMatchObject({ state: 'na', tag: 'NOT USED' })
  })

  it('one blocked check in a step outweighs its passed checks', () => {
    const d = dec(
      [BELOW_BUY],
      [c('sector', 'PASS'), c('news_events', 'BLOCK'), c('model_opinion', 'BLOCK')],
    )
    // Step 3 has its own line from the run (nothing unusual); a saved block on that step flags it.
    expect(brainSteps(d, RUN)[2]).toMatchObject({ state: 'warn', tag: 'FLAGGED' })
  })

  it('the stopping step, the decision and learning steps are never replaced', () => {
    const d = dec([BELOW_BUY], [c('model_opinion', 'PASS'), c('decision_rules', 'PASS')])
    const s = brainSteps(d, RUN)
    expect(s[4]).toMatchObject({ state: 'stop' })
    expect(s[6]!.state).toBe('word')
    expect(s[7]!.state).toBe('later')
  })
})
