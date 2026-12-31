// #319 groundwork: the "AI daily brief" is three plain sentences that say what the app already knows. No model writes
// them and nothing is invented: they are templated from the run's market mode and reason, its idea counts, and the
// existing "what changed" read matched against the owner's watchlist. A missing input says "not available".

import type { BrainChanges } from './changes'
import { changeHeadline, ideaChange } from './changes'
import { moodSentence } from './marketMood'

export type BriefInput = {
  mode: string | null
  /** The stored reason (banner headline), or null. */
  reason: string | null
  /** When the run decided (its `as_of`). */
  at: string
  /** All ideas the run listed, and the TRADE ideas that stand, and the ones the safety limits held back. */
  ideasTotal: number
  buys: number
  heldBack: number
  /** What changed since yesterday (null = not read), and the owner's watchlist symbols (null = not read). */
  changes: BrainChanges | null | undefined
  watchlist: string[] | null | undefined
}

export function marketSentence(i: Pick<BriefInput, 'mode' | 'reason' | 'at'>): string {
  return moodSentence(i)
}

export function ideasSentence(i: Pick<BriefInput, 'ideasTotal' | 'buys' | 'heldBack'>): string {
  if (i.ideasTotal === 0) return 'The Brain has no ideas on record for this run.'
  const n = (k: number, one: string, many: string) => `${k} ${k === 1 ? one : many}`
  const held = i.heldBack > 0 ? `, and ${n(i.heldBack, 'idea was', 'ideas were')} held back by safety limits` : ''
  return `The Brain looked at ${n(i.ideasTotal, 'idea', 'ideas')}: ${n(i.buys, 'is', 'are')} worth buying today${held}.`
}

/** Watchlist stocks whose idea is new, dropped or changed word since yesterday, in plain words. */
export function watchlistChanged(changes: BrainChanges, watchlist: string[]): string[] {
  const mine = new Set(watchlist.map((s) => s.toUpperCase()))
  return changes.ideas
    .filter((r) => mine.has(r.symbol.toUpperCase()))
    .map(ideaChange)
    .filter((c) => c.kind === 'new' || c.kind === 'dropped' || c.kind === 'word')
    .map((c) => `${c.symbol}: ${changeHeadline(c)}`)
}

export function watchlistSentence(i: Pick<BriefInput, 'changes' | 'watchlist'>): string {
  if (!i.changes || !i.watchlist) return 'What changed on your watchlist: not available just now.'
  if (!i.changes.comparable) return 'What changed on your watchlist: there is no earlier day to compare with.'
  if (i.watchlist.length === 0) return 'Your watchlist is empty, so there is nothing to compare.'
  const list = watchlistChanged(i.changes, i.watchlist)
  return list.length === 0
    ? 'No stock on your watchlist changed state since yesterday.'
    : `On your watchlist since yesterday, ${list.join(' ')}`
}

export function dailyBrief(i: BriefInput): string[] {
  return [marketSentence(i), ideasSentence(i), watchlistSentence(i)]
}
