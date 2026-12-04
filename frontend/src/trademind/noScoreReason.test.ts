import { describe, expect, it } from 'vitest'
import { NO_SCORE_CODES, noScoreText } from './noScoreReason'

describe('noScoreText', () => {
  it('returns the backend text for a reason', () => {
    expect(noScoreText({ code: 'stale_bar', text: 'This stock\'s latest daily prices are out of date.' })).toBe(
      'This stock\'s latest daily prices are out of date.',
    )
    expect(noScoreText({ code: 'unknown', text: '  No score today. The reason was not recorded.  ' })).toBe(
      'No score today. The reason was not recorded.',
    )
  })
  it('is null when there is no reason, so the screen keeps its own wording', () => {
    expect(noScoreText(null)).toBeNull()
    expect(noScoreText(undefined)).toBeNull()
    expect(noScoreText({ code: 'unknown', text: '   ' })).toBeNull()
  })
  it('lists the eight codes the backend can send', () => {
    expect([...NO_SCORE_CODES].sort()).toEqual(
      ['missing_bar', 'missing_input', 'no_active_model', 'not_checked_by_brain', 'not_replayed', 'stale_bar', 'too_little_history', 'unknown'].sort(),
    )
  })
})
