import { describe, expect, it } from 'vitest'

import { latestScoreNote } from './reportScore'

const row = (over: Record<string, unknown> = {}) =>
  ({ latest_score: 66, latest_score_source: 'ledger', latest_score_session: '2026-12-08', latest_score_model: 'swing_classifier v2', latest_score_age_sessions: 1, horizon_days: 5, ...over }) as Parameters<typeof latestScoreNote>[0]

describe('Reports: where the latest score came from (post-release item 4)', () => {
  it('names the day, the model and the source', () => {
    expect(latestScoreNote(row())).toEqual({ text: 'latest: 8 Dec · swing_classifier v2 · from the score ledger', old: false })
    expect(latestScoreNote(row({ latest_score_source: 'decision' }))?.text).toContain("from the brain's decision")
  })
  it('an age beyond the idea\'s own horizon reads "old result"', () => {
    const n = latestScoreNote(row({ latest_score_age_sessions: 9 }))
    expect(n?.old).toBe(true)
    expect(n?.text).toContain('old result')
    expect(latestScoreNote(row({ latest_score_age_sessions: 5 }))?.old).toBe(false) // inside the horizon
  })
  it('a missing part says "not recorded", never a made-up value', () => {
    const n = latestScoreNote(row({ latest_score_source: null, latest_score_session: null, latest_score_model: null, latest_score_age_sessions: null }))
    expect(n?.text).toBe('latest: day not recorded · model not recorded · from not recorded')
    expect(n?.old).toBe(false)
  })
  it('no latest score, or an older server that sends no source field: no line', () => {
    expect(latestScoreNote(row({ latest_score: null }))).toBeNull()
    expect(latestScoreNote(row({ latest_score_source: undefined }))).toBeNull()
  })
})
