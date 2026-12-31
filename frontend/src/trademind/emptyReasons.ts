// Why a brain screen is empty, in plain words, built ONLY from what the API said. "No ideas today because the
// market is weak" and "the run failed" are different things and must never read the same. If the API does not
// say why, these return a neutral fact ("no stock passed the brain's checks"), never a made-up reason.

import type { BrainBanner, BrainDecision, BrainHealth } from '../api/types'
import { formatDateTime } from '../lib/format'
import { saidThen } from './marketMood'
import { withoutScorePercent } from './scoreText'
import { whyNotTrade } from './whyNotTrade'

/**
 * A note when the brain's NEWEST nightly run did not finish, so the screen is showing an older run.
 * /brain/runs/latest only returns finished runs; /brain/health reports the newest run of any status.
 */
export function runFailedNote(latestStartedAt: string | undefined, health: BrainHealth | undefined): string | null {
  const last = health?.last_run
  if (!last || last.kind !== 'nightly' || last.status !== 'failed') return null
  if (latestStartedAt && new Date(last.started_at).getTime() <= new Date(latestStartedAt).getTime()) return null
  const shown = latestStartedAt ? ` This page shows the earlier run from ${formatDateTime(latestStartedAt)}.` : ''
  return `The brain's newest run (${formatDateTime(last.started_at)}) did not finish.${shown}`
}

/**
 * Why there are no TRADE ideas (or no ideas at all) in a finished run. `ideaCount` = all ideas the run scored,
 * `tradeCount` = how many are actionable TRADE ideas. Null when there ARE TRADE ideas (nothing to explain).
 */
export function noTradeReason(banner: BrainBanner, ideaCount: number, tradeCount: number, experimentCount = 0): string | null {
  if (tradeCount > 0) return null
  const headline = banner.headline ? ` ${saidThen(banner.headline)}` : ''
  // #697: stocks did pass the checks, but none of those ideas is a recommendation.
  if (experimentCount > 0 && banner.mode !== 'NO_NEW_TRADES') {
    return `No BUY ideas today: ${experimentCount === 1 ? '1 stock that passed the checks is a research experiment' : `${experimentCount} stocks that passed the checks are research experiments`}, not a recommendation.${headline}`
  }
  if (banner.mode === 'NO_NEW_TRADES') {
    return `No BUY ideas today: the brain was in "No new trades" mode at its last nightly decision, so it chose nothing new. Stocks you hold are still watched.${headline}`
  }
  if (banner.mode === 'DEFENSIVE') {
    return `No BUY ideas today: the brain was in "Careful" mode at its last nightly decision (at most two new ideas, each needing extra proof) and no stock passed its checks.${headline}`
  }
  if (ideaCount === 0) return "The brain's last run had no stocks to look at, so there are no ideas."
  return "No BUY ideas today: none of the stocks passed the brain's checks. The others are listed as WATCH, WAIT or AVOID."
}

const RISK_SAID_NO = 'the risk check said no'

/**
 * Ideas the brain itself wanted to trade (TRADE) but lowered to WATCH only because the safety limits said no
 * (the stored `downgrade_reason` of a risk-check downgrade). An owner overrule is a judgement, never a limit.
 * `reason` is the most common refusal reason, in the words the risk check gave.
 */
export function blockedByLimits(ideas: BrainDecision[]): { total: number; reason: string | null; reasonCount: number } | null {
  const blocked = ideas.filter(
    (d) =>
      d.kind === 'idea' &&
      d.overruled_word == null &&
      d.downgraded_from === 'TRADE' &&
      // The server's own reading of why the idea is not a TRADE (`why_not`, one source): safety limits said no.
      whyNotTrade(d).some((i) => i.kind === 'risk_no_room'),
  )
  if (blocked.length === 0) return null
  const tally = new Map<string, number>()
  for (const d of blocked) {
    const after = (d.downgrade_reason ?? '').split(`${RISK_SAID_NO}:`)[1]?.trim().replace(/\.$/, '') ?? ''
    if (after) tally.set(withoutScorePercent(after), (tally.get(withoutScorePercent(after)) ?? 0) + 1)
  }
  let reason: string | null = null
  let reasonCount = 0
  for (const [text, n] of tally) {
    if (n > reasonCount) {
      reason = text
      reasonCount = n
    }
  }
  return { total: blocked.length, reason, reasonCount }
}

/**
 * One plain line when the brain DID find ideas worth trading but safety limits blocked every one of them, so a
 * screen can tell "nothing good" from "everything blocked". Null when any TRADE idea stands (`tradeCount` > 0) or
 * nothing was blocked. Built only from the run's own decisions; it changes no decision or limit.
 */
export function blockedByLimitsLine(ideas: BrainDecision[], tradeCount: number): string | null {
  if (tradeCount > 0) return null
  const b = blockedByLimits(ideas)
  if (!b) return null
  const found = b.total === 1 ? '1 idea worth trading' : `${b.total} ideas worth trading`
  const blocked = b.total === 1 ? 'it was blocked' : `all ${b.total} were blocked`
  const why = b.reason ? ` Most common reason (${b.reasonCount} of ${b.total}): ${b.reason}.` : ''
  return `The brain found ${found} today, but ${blocked} by safety limits. No new trades.${why}`
}
