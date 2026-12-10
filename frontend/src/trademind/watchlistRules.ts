// "My Watchlist" (new look, pages/WatchlistNew.tsx): each person's own list joined with the brain's latest run.
// Pure functions, no hooks. The list itself comes from GET /me/watchlist; tonight's word, score and "what it is
// waiting for" come only from the brain's stored decision for that stock. A stock the brain did not check tonight
// says so — nothing is guessed. This list never changes which stocks the bot trades.

import type { BrainDecision, BrainRun, FavouriteState, FavouriteStateName, MyWatchlistItem } from '../api/types'
import { stopOf } from './brainSteps'
import { finalWord, ideasFrom, shownWord } from './live'
import { experimentNote, isBuyIdea, isExperimentTrade } from './recommendation'
import { scoreRank, type ScoreRank } from './scoreText'
import { oneReason } from './today/answerRules'
import { changeLines } from './WhatWouldChange'

export type WatchTab = 'all' | 'watching' | 'close' | 'removed'

export type WatchRow = {
  item: MyWatchlistItem
  /** The brain's decision for this stock on its latest run, if it checked it. */
  decision: BrainDecision | null
  word: string | null
  rank: ScoreRank | null
  waitingFor: string
  /** The server's plain-English state of this favourite (prices, history, score), when it sent one. */
  favourite: FavouriteState | null
  close: boolean
  removed: boolean
}

export const NOT_CHECKED = 'The brain did not check this stock on its last run.'

/** Short plain-English label for each state of a favourite. Never a trade word. */
export const FAVOURITE_LABEL: Record<FavouriteStateName, string> = {
  not_a_share: 'Not a share',
  waiting_for_data: 'Waiting for prices',
  insufficient_history: 'Too new to score',
  stale_data: 'Old prices',
  unsupported_model: 'No model yet',
  could_not_score: 'Not scored',
  waiting_for_scan: 'Waiting for the scan',
  analyzed: 'Scored',
}

/** The favourite's own score as a whole number 0 to 100, only when it was scored. Not a rank among ideas. */
export function favouritePoints(f: FavouriteState | null | undefined): number | null {
  if (!f || f.state !== 'analyzed' || f.score == null || !Number.isFinite(f.score)) return null
  return Math.round(Math.max(0, Math.min(1, f.score)) * 100)
}

/** A TRADE tonight, or an idea that passed every check up to the account's safety limits (stopped at step 6 only). */
export function isCloseToTrade(d: BrainDecision | null): boolean {
  if (!d || d.kind !== 'idea') return false
  // #697: only an idea the server calls a recommendation can be close to a buy.
  if (finalWord(d) === 'TRADE') return isBuyIdea(d)
  return d.recommendation?.status === 'recommendation' && stopOf(d)?.step === 6
}

/** "What it is waiting for": the first stored "what would change" line, else the one short reason. */
export function waitingFor(d: BrainDecision | null): string {
  if (!d) return NOT_CHECKED
  const word = finalWord(d)
  if (isExperimentTrade(d)) return `${experimentNote(d).label}. ${experimentNote(d).reason}`
  if (word === 'TRADE') return 'Nothing: it is a BUY on the brain’s last run.'
  const first = changeLines(d)[0]
  return first ? first.text : oneReason(d)
}

/** "ABC is now XYZ (changed 10 Nov 2026)": the same stock under a new symbol. */
export function renamedText(n: { old_symbol: string; new_symbol: string; changed_on: string }): string {
  const d = new Date(`${n.changed_on}T00:00:00`)
  const when = Number.isNaN(d.getTime())
    ? n.changed_on
    : d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })
  return `${n.old_symbol} is now ${n.new_symbol} (changed ${when})`
}

/** One row per stock on the list, with tonight's read from the run (when there is a run). */
export function watchRows(items: MyWatchlistItem[], run: BrainRun | undefined): WatchRow[] {
  const ideas = run ? ideasFrom(run) : []
  const dayScores = ideas.map((d) => d.confidence)
  const bySymbol = new Map((run?.decisions ?? []).map((d) => [d.symbol.toUpperCase(), d] as const))
  return items.map((item) => {
    // After a rename the brain knows the stock under its new symbol: the same stock keeps its read.
    const decision =
      bySymbol.get((item.renamed?.new_symbol ?? item.symbol).toUpperCase()) ?? bySymbol.get(item.symbol.toUpperCase()) ?? null
    const favourite = item.removed_at == null ? (item.favourite ?? null) : null
    // The brain's read wins when it has one. Without it, say what is actually true about the favourite
    // instead of a bare "not checked".
    const own = !decision && favourite ? favourite.text : null
    return {
      item,
      decision,
      favourite,
      word: decision ? shownWord(decision) : null,
      rank: decision && decision.kind === 'idea' ? scoreRank(decision.confidence, dayScores) : null,
      waitingFor: own ?? (run ? waitingFor(decision) : 'The brain’s last run could not be loaded.'),
      close: isCloseToTrade(decision),
      removed: item.removed_at != null,
    }
  })
}

/** The rows for a tab. All = on the list now (Watching + Close to a TRADE); Removed = taken off. */
export function rowsFor(rows: WatchRow[], tab: WatchTab): WatchRow[] {
  switch (tab) {
    case 'all':
      return rows.filter((r) => !r.removed)
    case 'watching':
      return rows.filter((r) => !r.removed && !r.close)
    case 'close':
      return rows.filter((r) => !r.removed && r.close)
    case 'removed':
      return rows.filter((r) => r.removed)
  }
}

export function tabCounts(rows: WatchRow[]): Record<WatchTab, number> {
  return {
    all: rowsFor(rows, 'all').length,
    watching: rowsFor(rows, 'watching').length,
    close: rowsFor(rows, 'close').length,
    removed: rowsFor(rows, 'removed').length,
  }
}

/** "12 Oct" in India time. */
export function addedDate(iso: string): string {
  return new Intl.DateTimeFormat('en-IN', { day: 'numeric', month: 'short', timeZone: 'Asia/Kolkata' }).format(new Date(iso))
}
