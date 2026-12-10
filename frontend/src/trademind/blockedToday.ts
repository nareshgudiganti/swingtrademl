// INT-11: the one plain line that says why there are no new ideas today when the Brain DID find ideas but every one
// was held back. Built from GET /brain/blocked-ideas (owner only; same recogniser the idea pages use). Display only.

import type { BlockedIdeasSummary } from '../api/types'

/** Short reason, in plain words, for each stable rule key the server sends. An unknown key falls back to the server's text. */
const REASON: Record<string, string> = {
  market_no_new_trades: 'the market mode is "no new trades"',
  defensive_limit: 'the careful market only allows the strongest few ideas',
  defensive_half_size: 'in a careful market each buy is cut to half size, and that is below the minimum',
  slots_taken_by_stronger: 'the free position slots went to stronger ideas',
  slots_full: 'every position slot is already in use',
  one_per_sector_run: 'a stronger idea from the same sector was taken first',
  one_per_sector_held: 'the account already holds a stock in that sector',
  sector_cap: 'the sector limit was reached',
  room_after_stronger: 'there was not enough free room left for the minimum position size',
  deployable_room: 'there was not enough free room under the market-conditions limit',
  min_position: 'the position would be smaller than the minimum size',
  cash_reserve: 'buying would leave too little cash in reserve',
  cash: 'there was not enough free cash',
  drawdown: 'the account is too far below its peak',
  owner_paused: 'new buys are switched off',
  not_stated: 'a safety limit (the stored reason does not say which)',
}

export const reasonWords = (key: string, example?: string): string => REASON[key] ?? (example ? `a safety limit: ${example}` : 'a safety limit')

export type BlockedToday = {
  total: number
  /** The most common rule today, and how many ideas it held back. */
  topKey: string
  topCount: number
  rules: { key: string; count: number; words: string; example: string | null }[]
}

/** Today's blocked ideas for the run of `runDay` (IST date, YYYY-MM-DD). Null when the read has none for that day. */
export function blockedToday(s: BlockedIdeasSummary | undefined, runDay: string): BlockedToday | null {
  const day = s?.days.find((d) => d.day === runDay)
  if (!s || !day || day.blocked <= 0) return null
  const rules = Object.entries(day.by_rule)
    .sort((a, b) => b[1] - a[1])
    .map(([key, count]) => ({ key, count, words: reasonWords(key, s.example_by_rule[key]), example: s.example_by_rule[key] ?? null }))
  if (rules.length === 0) return null
  return { total: day.blocked, topKey: rules[0]!.key, topCount: rules[0]!.count, rules }
}

/** "No new ideas today: every idea was held back by <reason>". Only when the Brain has no tradeable idea left. */
export function whyNoIdeasLine(b: BlockedToday): string {
  const only = b.rules.length === 1
  const lead = b.total === 1 ? 'the idea was' : 'every idea was'
  return only
    ? `No new ideas today: ${lead} held back because ${b.rules[0]!.words}.`
    : `No new ideas today: ${lead} held back by safety limits, mostly because ${b.rules[0]!.words} (${b.topCount} of ${b.total}).`
}

/** The IST calendar date of a run's as_of, as YYYY-MM-DD. */
export function istDay(asOf: string): string {
  const d = new Date(asOf)
  if (Number.isNaN(d.getTime())) return asOf.slice(0, 10)
  return d.toLocaleDateString('en-CA', { timeZone: 'Asia/Kolkata' })
}
