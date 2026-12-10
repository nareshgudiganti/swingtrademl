// INT-11: the one plain line that says why there are no new ideas today when the Brain DID find ideas but every one
// was held back. Built from GET /brain/blocked-ideas (owner only; same recogniser the idea pages use). Display only.

import type { BlockedIdeasSummary } from '../api/types'

/** What is shown when the server sent no sentence for a rule: nothing is made up. */
export const NO_SENTENCE = 'the server did not send the reason for this limit'

export type BlockedToday = {
  total: number
  /** The most common rule today, and how many ideas it held back. */
  topKey: string
  topCount: number
  /** `text` is the server's own sentence for the rule (the "what would change" wording), shown as sent. */
  rules: { key: string; count: number; text: string | null }[]
}

/** Today's blocked ideas for the run of `runDay` (IST date, YYYY-MM-DD). Null when the read has none for that day. */
export function blockedToday(s: BlockedIdeasSummary | undefined, runDay: string): BlockedToday | null {
  const day = s?.days.find((d) => d.day === runDay)
  if (!s || !day || day.blocked <= 0) return null
  // That day's own sentence first (its numbers match the run shown); the all-days example only when the day has none.
  const dayText = s.example_by_rule_by_day?.[runDay] ?? day.example_by_rule ?? {}
  const rules = Object.entries(day.by_rule)
    .sort((a, b) => b[1] - a[1])
    .map(([key, count]) => ({ key, count, text: dayText[key] ?? s.example_by_rule[key] ?? null }))
  if (rules.length === 0) return null
  return { total: day.blocked, topKey: rules[0]!.key, topCount: rules[0]!.count, rules }
}

/** "No new ideas today: every idea was held back." plus the server's sentence for the most common rule. The server's
 *  sentence says what would have to change, so the lead-in around it says so too (the sentence itself is never edited). */
export function whyNoIdeasLine(b: BlockedToday): string {
  const lead = b.total === 1 ? 'the idea was' : 'every idea was'
  const top = b.rules[0]!
  const sentence = top.text ?? `Not available: ${NO_SENTENCE}.`
  return b.rules.length === 1
    ? `No new ideas today: ${lead} held back by a safety limit. What would change that: ${sentence}`
    : `No new ideas today: ${lead} held back by safety limits. Most common (${b.topCount} of ${b.total}), what would change that: ${sentence}`
}

/** The IST calendar date of a run's as_of, as YYYY-MM-DD. */
export function istDay(asOf: string): string {
  const d = new Date(asOf)
  if (Number.isNaN(d.getTime())) return asOf.slice(0, 10)
  return d.toLocaleDateString('en-CA', { timeZone: 'Asia/Kolkata' })
}
