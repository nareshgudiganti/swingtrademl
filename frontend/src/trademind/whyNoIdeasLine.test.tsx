import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import type { BlockedIdeasSummary } from '../api/types'
import { blockedToday, istDay, reasonWords, whyNoIdeasLine } from './blockedToday'
import { WhyNoIdeasView } from './WhyNoIdeasLine'

// Fictional: 252 ideas, all held back by the minimum-size rule
const s = (by_rule: Record<string, number>, day = '2026-12-09'): BlockedIdeasSummary => ({
  book: 'paper',
  blocked_total: Object.values(by_rule).reduce((a, b) => a + b, 0),
  by_rule,
  example_by_rule: { min_position: 'Needs about ₹5,000 of room under the cap (today ₹3,000).', zz_new: 'Something new.' },
  days: [{ day, blocked: Object.values(by_rule).reduce((a, b) => a + b, 0), by_rule }],
})
const clean = (h: string) => h.replace(/<!-- -->/g, '')

describe('INT-11 why no ideas line', () => {
  it('one rule: every idea was held back because of it', () => {
    const b = blockedToday(s({ min_position: 252 }), '2026-12-09')!
    expect(whyNoIdeasLine(b)).toBe('No new ideas today: every idea was held back because the position would be smaller than the minimum size.')
  })
  it('several rules: names the most common with its count', () => {
    const b = blockedToday(s({ min_position: 200, slots_full: 52 }), '2026-12-09')!
    expect(whyNoIdeasLine(b)).toContain('mostly because the position would be smaller than the minimum size (200 of 252)')
  })
  it('an unknown rule shows the server text, never an invented reason', () => {
    expect(reasonWords('zz_new', 'Something new.')).toBe('a safety limit: Something new.')
    expect(reasonWords('zz_other')).toBe('a safety limit')
  })
  it('nothing blocked for the run day, or no data, gives no line', () => {
    expect(blockedToday(s({ min_position: 3 }, '2026-12-08'), '2026-12-09')).toBeNull()
    expect(blockedToday(undefined, '2026-12-09')).toBeNull()
  })
  it('the view has the line and a "See why" breakdown', () => {
    const html = clean(renderToString(<WhyNoIdeasView b={blockedToday(s({ min_position: 200, slots_full: 52 }), '2026-12-09')!} />))
    expect(html).toContain('No new ideas today')
    expect(html).toContain('See why')
    expect(html).toContain('200 of 252')
    expect(html).toContain('52 of 252: every position slot is already in use')
  })
  it('run date is read in IST', () => {
    expect(istDay('2026-12-08T20:00:00Z')).toBe('2026-12-09')
  })
})
