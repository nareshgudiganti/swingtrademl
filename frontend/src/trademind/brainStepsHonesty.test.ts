// #242 AC-14: the stock page marks the step that stopped an idea "Stopped here" and never shows a guessed pass for
// the steps after it. Tests only; the functions under test are the pure ones in brainSteps.ts.
import { describe, expect, it } from 'vitest'

import type { BrainDecision, BrainRun } from '../api/types'
import { brainSteps, NOT_RECORDED, stopOf } from './brainSteps'
import { stepDetail } from './stepDetails'

const dec = (word: string, reasons: string[], over: Partial<BrainDecision> = {}): BrainDecision =>
  ({
    id: 1, run_id: 'r1', symbol: 'TESTCO', kind: 'idea', word, reasons, entry_low: 100, entry_high: 102,
    target: 108, stop: 96, qty: 0, horizon_days: 15, confidence: 0.7, honest_score: null, evidence_text: null,
    downgraded_from: null, downgrade_reason: null, overruled_word: null, overrule_reason: null, overruled_by: null,
    overruled_at: null, ...over,
  }) as BrainDecision

const RUN = {
  run_id: 'r1', kind: 'nightly', as_of: '2026-12-03', live: true, banner: { mode: 'NORMAL', headline: null },
  quality: { overall: { fresh: true, issues: [] }, stale: [] }, situations: [],
  decisions: [{ kind: 'idea', confidence: 0.7 }],
} as unknown as BrainRun

// One stored reason per stopping step, using the wording the backend rules write (whyNotTrade.ts RULES).
const STOPS: { step: number; reason: string }[] = [
  { step: 1, reason: 'No price data for this stock.' },
  { step: 2, reason: 'The market is careful and this stock is falling.' },
  { step: 3, reason: "Sector rank 9 is outside the top 5: sector ranks 9 outside the top 5." },
  { step: 4, reason: 'Similar cases lost money in the past.' },
  { step: 5, reason: 'Model score 30% is below the buy level 60%.' },
  { step: 6, reason: 'Good idea, but the risk check said no: no room in the account.' },
  { step: 7, reason: "The trade plan's prices are not usable." },
]

describe('brainSteps honesty (AC-14)', () => {
  for (const { step, reason } of STOPS) {
    it(`stopped at step ${step}: the stopping step is marked (step 7 shows the reason on the word), later steps never claim a pass`, () => {
      const d = dec('WATCH', [reason])
      expect(stopOf(d)?.step).toBe(step)
      const s = brainSteps(d, RUN)
      expect(s).toHaveLength(8)
      if (step === 7) {
        // The deciding step is the stop: its line starts with the stored reason and its tag is the word.
        expect(s.some((x) => x.tag === 'Stopped here')).toBe(false)
        expect(s[6]).toMatchObject({ state: 'word', tag: 'WATCH' })
        expect(s[6]!.line).toContain(stopOf(d)!.why.text)
      } else {
        expect(s.filter((x) => x.tag === 'Stopped here').map((x) => x.n)).toEqual([step])
        expect(s[step - 1]).toMatchObject({ state: 'stop', tag: 'Stopped here' })
      }
      // No step after the stop may be a pass ('ok') unless it is a fact stored for the whole run (data, market, score).
      const wholeRun = new Set([1, 2, 5])
      for (const x of s.slice(step)) {
        if (x.n >= 7) continue
        if (wholeRun.has(x.n)) continue
        expect(x.state, `step ${x.n}`).toBe('none')
        expect(x.tag).toBe('Not recorded')
      }
      expect(s[7]).toMatchObject({ state: 'later' })
    })
  }

  it('step 6 after an earlier stop says exactly the not-recorded line, never PASSED', () => {
    const s = brainSteps(dec('WAIT', ['Model score 30% is below the buy level 60%.']), RUN)
    expect(s[5]).toMatchObject({ state: 'none', line: NOT_RECORDED, tag: 'Not recorded' })
    expect(s.some((x) => x.tag === 'PASSED')).toBe(false)
  })

  it('a stop at step 3 leaves step 4 as not recorded when no similar-case record exists', () => {
    const s = brainSteps(dec('WATCH', ['Sector ranks 9 of 15, outside the top 5.']), RUN)
    expect(s[3]).toMatchObject({ n: 4, state: 'none', line: NOT_RECORDED })
  })

  it('a TRADE has no stop and no step is marked "Stopped here"', () => {
    const d = dec('TRADE', ['Strong trend'])
    expect(stopOf(d)).toBeNull()
    expect(brainSteps(d, RUN).some((x) => x.tag === 'Stopped here')).toBe(false)
  })

  it('a decision with no stored reason is not given an invented stop', () => {
    expect(stopOf(dec('WATCH', []))).toBeNull()
  })
})

// A run saved with no quality record at all (null, {} or no stale list) must not crash the stock page, and must
// say "Data quality not recorded" (toward caution), never "fresh".
describe('a run with an empty quality record', () => {
  for (const quality of [null, undefined, {}, { overall: null }]) {
    it(`does not crash and never says fresh (quality = ${JSON.stringify(quality) ?? 'undefined'})`, () => {
      const run = { ...RUN, quality } as unknown as BrainRun
      const d = dec('WATCH', ['Model score 30% is below the buy level 60%.'])
      const step1 = brainSteps(d, run)[0]!
      expect(step1.line).toContain('Data quality not recorded')
      expect(step1.state).toBe('none')
      expect(step1.line.toLowerCase()).not.toContain('were fresh')
      const bullets = stepDetail(d, run, 1).bullets.map((b) => b.text).join(' ')
      expect(bullets).toContain('Data quality not recorded')
      expect(bullets).not.toContain('were fresh')
    })
  }
})
