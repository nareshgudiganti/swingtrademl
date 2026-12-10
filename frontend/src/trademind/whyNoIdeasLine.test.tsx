import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import type { BlockedIdeasSummary } from '../api/types'
import { blockedToday, istDay, whyNoIdeasLine } from './blockedToday'
import { WhyNoIdeasView } from './WhyNoIdeasLine'
import blockedSource from './blockedToday.ts?raw'

// Fictional: 252 ideas, all held back by the minimum-size rule
const s = (by_rule: Record<string, number>, day = '2026-12-09'): BlockedIdeasSummary => ({
  book: 'paper',
  blocked_total: Object.values(by_rule).reduce((a, b) => a + b, 0),
  by_rule,
  example_by_rule: { min_position: 'Needs about ₹5,000 of room under the cap (today ₹3,000).', slots_full: 'A position slot would need to free up (today every slot is in use).' },
  days: [{ day, blocked: Object.values(by_rule).reduce((a, b) => a + b, 0), by_rule }],
})
const clean = (h: string) => h.replace(/<!-- -->/g, '')

describe('INT-11 why no ideas line', () => {
  it("one rule: shows the server's sentence as sent", () => {
    const b = blockedToday(s({ min_position: 252 }), '2026-12-09')!
    expect(whyNoIdeasLine(b)).toBe('No new ideas today: every idea was held back by a safety limit. What would change that: Needs about ₹5,000 of room under the cap (today ₹3,000).')
  })
  it('several rules: the most common rule with its count and its server sentence', () => {
    const b = blockedToday(s({ min_position: 200, slots_full: 52 }), '2026-12-09')!
    expect(whyNoIdeasLine(b)).toContain('Most common (200 of 252), what would change that: Needs about ₹5,000')
  })
  it('a rule with no server sentence says not available, never an invented reason', () => {
    const b = blockedToday(s({ zz_new: 5 }), '2026-12-09')!
    expect(whyNoIdeasLine(b)).toContain('Not available')
  })
  it('no wording table is left in the screen code', () => {
    expect(blockedSource).not.toMatch(/the market mode is|smaller than the minimum size|every position slot/)
  })
  it("uses the run day's own sentence, not the all-days example", () => {
    const sum = { ...s({ min_position: 5 }), example_by_rule_by_day: { '2026-12-09': { min_position: "Needs about ₹4,000 of room (today ₹1,000)." }, '2026-12-08': { min_position: 'Other day.' } } }
    expect(whyNoIdeasLine(blockedToday(sum, '2026-12-09')!)).toContain('₹4,000')
  })
  it('falls back to the all-days example only when the day has none', () => {
    const sum = { ...s({ min_position: 5 }), example_by_rule_by_day: { '2026-12-08': { min_position: 'Other day.' } } }
    expect(whyNoIdeasLine(blockedToday(sum, '2026-12-09')!)).toContain('₹5,000')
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
    expect(html).toContain('52 of 252: A position slot would need to free up')
  })
  it('run date is read in IST', () => {
    expect(istDay('2026-12-08T20:00:00Z')).toBe('2026-12-09')
  })
})
