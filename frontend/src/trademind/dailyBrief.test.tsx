import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import { DailyBriefView } from './DailyBrief'
import { dailyBrief, ideasSentence, marketSentence, watchlistSentence } from './briefSentences'
import type { BrainChanges } from './changes'
import { ACTIONABLE } from './recommendationFixtures'

const side = (word: string) => ({ recommendation: ACTIONABLE, word, brain_word: word, overruled_word: null, overrule_reason: null, reasons: [], downgraded_from: null, downgrade_reason: null, rank: 1, rank_of: 10, score_kind: 'k' })
const changes = (rows: BrainChanges['ideas'], comparable = true): BrainChanges => ({ comparable, note: null, current: null, previous: null, ideas: rows })
const clean = (s: string) => s.replace(/<!-- -->/g, '')

describe('AI daily brief (#319 groundwork)', () => {
  it('market sentence uses the mode word and the stored reason', () => {
    expect(marketSentence({ mode: 'DEFENSIVE', reason: 'Fewer stocks are above their 50-day average.', at: '2026-12-09T10:20:00Z' })).toBe(
      'Market mood at the last nightly Brain decision (9 Dec 2026, 3:50 pm IST): careful. The Brain said then: “Fewer stocks are above their 50-day average.” This is not the live market.',
    )
    expect(marketSentence({ mode: null, reason: null, at: '2026-12-09T10:20:00Z' })).toContain('not recorded')
  })
  it('ideas sentence counts ideas and those held back', () => {
    expect(ideasSentence({ ideasTotal: 252, buys: 0, heldBack: 252 })).toBe('The Brain looked at 252 ideas: 0 are worth buying today, and 252 ideas were held back by safety limits.')
    expect(ideasSentence({ ideasTotal: 3, buys: 1, heldBack: 0 })).toBe('The Brain looked at 3 ideas: 1 is worth buying today.')
    expect(ideasSentence({ ideasTotal: 0, buys: 0, heldBack: 0 })).toContain('no ideas')
  })
  it('names only watchlist stocks that changed', () => {
    const c = changes([
      { symbol: 'FICTO1', now: side('TRADE'), before: side('WATCH'), held_now: false },
      { symbol: 'FICTO2', now: side('WATCH'), before: side('WATCH'), held_now: false },
      { symbol: 'OTHER', now: side('TRADE'), before: null, held_now: false },
    ])
    const t = watchlistSentence({ changes: c, watchlist: ['ficto1', 'FICTO2'] })
    expect(t).toContain('FICTO1: Changed from WATCH yesterday to TRADE today.')
    expect(t).not.toContain('FICTO2')
    expect(t).not.toContain('OTHER')
  })
  it('unavailable, not comparable, empty and unchanged are explicit', () => {
    expect(watchlistSentence({ changes: undefined, watchlist: [] })).toContain('not available')
    expect(watchlistSentence({ changes: changes([], false), watchlist: ['A'] })).toContain('no earlier day')
    expect(watchlistSentence({ changes: changes([]), watchlist: [] })).toContain('empty')
    expect(watchlistSentence({ changes: changes([]), watchlist: ['A'] })).toContain('No stock on your watchlist changed')
  })
  it('is exactly three sentences in the card', () => {
    const s = dailyBrief({ mode: 'NORMAL', reason: null, at: '2026-12-09T10:20:00Z', ideasTotal: 2, buys: 2, heldBack: 0, changes: changes([]), watchlist: ['A'] })
    expect(s).toHaveLength(3)
    expect(clean(renderToString(<DailyBriefView sentences={s} />))).toContain('Daily brief')
  })
})
