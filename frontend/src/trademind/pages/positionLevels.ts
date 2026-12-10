// Where an open position sits between its stop, half-profit mark and target.
// Display only: nothing here sells or changes a stop. The levels are the app's trading plan, read from the
// server (trademind/tradingRules.ts), never written here.

import type { PositionState } from '../../api/types'
import { plan } from '../tradingRules'

/** The three lines in percent: stop (negative), half-profit, target. */
export function levels(): { stop: number; half: number; target: number } {
  const p = plan()
  return { stop: -p.stopPct, half: p.halfPct, target: p.targetPct }
}
/** "Near" means within this many percentage points of a line. */
const NEAR_PTS = 1

export type LevelState =
  | 'stop'
  | 'near_stop'
  | 'target'
  | 'near_target'
  | 'half'
  | 'near_half'
  | 'watch'
  | 'hold'
  | 'no_stop'
  | 'no_price'

export type Level = {
  state: LevelState
  /** Short tag for the table, e.g. "Near stop". */
  tag: string
  /** Headline for the Act Today card, e.g. "Near stop". */
  title: string
  /** One plain sentence on what to consider. */
  advice: string
  tone: 'red' | 'amber' | 'green' | 'blue' | 'grey'
  /** True when the owner may need to act today. */
  act: boolean
}

const pts = (n: number) => n.toFixed(1)

const fmt = (n: number) => `${n < 0 ? '−' : '+'}${Number(Math.abs(n).toFixed(1))}%`

/** The lines a position is judged against, in percent of its entry price. A level the position did not store is
 *  null (shown as "unavailable"); it is never filled from the plan. */
export type LevelSet = { stop: number | null; half: number | null; target: number | null }

/** One place that words a state. `targetFromPlan` is true only for the plan-only helper `levelFor` (tests and
 *  screens with no stored levels); a position's own target is worded as "your" target. */
function describe(
  state: Exclude<LevelState, 'no_price' | 'no_stop'>,
  lv: { stop: number; half: number | null; target: number },
  retPct: number,
  targetFromPlan = false,
): Level {
  const days = plan().days
  const stopTxt = fmt(lv.stop)
  const targetTxt = fmt(lv.target)
  const halfTxt = lv.half === null ? '' : fmt(lv.half)
  const stopWords = lv.stop < 0 ? `your ${stopTxt} stop` : `your raised stop at ${stopTxt}`
  const targetWords = targetFromPlan ? `the ${targetTxt} target of the app's ${days}-day plan` : `your ${targetTxt} target`
  const targetNear = targetFromPlan ? `your ${targetTxt} target (${days}-day plan)` : `your ${targetTxt} target`
  switch (state) {
    case 'stop':
      return { state, tag: 'Stop reached', title: 'Stop reached', advice: `It hit ${stopWords}. Consider selling now.`, tone: 'red', act: true }
    case 'target':
      return { state, tag: 'Target reached', title: 'Target reached', advice: `It hit ${targetWords}. Consider booking profit.`, tone: 'green', act: true }
    case 'near_target':
      return { state, tag: 'Near target', title: 'Near target', advice: `${pts(lv.target - retPct)}% from ${targetNear}. Consider booking profit at the target.`, tone: 'green', act: true }
    case 'half':
      return { state, tag: 'Sell half', title: 'Half-profit reached', advice: `At or above ${halfTxt}. Review selling half of your position.`, tone: 'amber', act: true }
    case 'near_stop':
      return { state, tag: 'Near stop', title: 'Near stop', advice: `${pts(retPct - lv.stop)}% from ${stopWords}. Consider selling if it falls further.`, tone: 'red', act: true }
    case 'near_half':
      return { state, tag: 'Near half-profit', title: 'Near half-profit', advice: `${pts((lv.half ?? 0) - retPct)}% from ${halfTxt}. Be ready to sell half.`, tone: 'amber', act: true }
    case 'watch':
      return { state, tag: 'Watch', title: 'Watch', advice: 'The brain says watch this one.', tone: 'blue', act: false }
    default:
      return { state: 'hold', tag: 'Hold', title: 'Hold', advice: 'Nothing to do. Keep holding.', tone: 'grey', act: false }
  }
}

/** `retPct` is the return since purchase in percent (e.g. -3.5). The plan's levels only: the fallback for a server
 *  that does not send `position_state` (an older one), and for screens that have no stored stop to read. */
export function levelFor(retPct: number, watch = false): Level {
  const { stop: STOP_PCT, half: HALF_PCT, target: TARGET_PCT } = levels()
  let state: Exclude<LevelState, 'no_price'>
  if (retPct <= STOP_PCT) state = 'stop'
  else if (retPct >= TARGET_PCT) state = 'target'
  else if (retPct >= TARGET_PCT - NEAR_PTS) state = 'near_target'
  else if (retPct >= HALF_PCT) state = 'half'
  else if (retPct <= STOP_PCT + NEAR_PTS) state = 'near_stop'
  else if (retPct >= HALF_PCT - NEAR_PTS) state = 'near_half'
  else if (watch) state = 'watch'
  else state = 'hold'
  return describe(state, { stop: STOP_PCT, half: HALF_PCT, target: TARGET_PCT }, retPct, true)
}

/** The server's state for a position (C4), worded. It was judged against the position's own stored stop and target;
 *  a position with no stored stop is "unavailable", never judged on the plan's percentages. */
export function levelFromState(ps: PositionState, retPct: number): Level {
  if (ps.state === 'no_price') return NO_PRICE_LEVEL
  if (ps.state === 'no_stop' || ps.stop_pct === null) return NO_STOP_LEVEL
  const target = ps.target_pct ?? Number.POSITIVE_INFINITY // no stored target: no "near target" wording is reachable
  return describe(ps.state, { stop: ps.stop_pct, half: ps.half_pct, target }, retPct)
}

/** The lines the server judged this position against (its own stored ones; null where it stored none). */
export function levelSetOf(ps: PositionState): LevelSet {
  return { stop: ps.stop_pct, half: ps.half_pct, target: ps.target_pct }
}

/** Position of a return on the stop…target bar, 0–100. */
export function barPercent(retPct: number, lv: { stop: number; target: number } = levels()): number {
  const { stop, target } = lv
  const v = ((retPct - stop) / (target - stop)) * 100
  return Math.max(0, Math.min(100, v))
}

export const priceAt = (entry: number, pct: number) => entry * (1 + pct / 100)

/** What a position nobody has priced yet reads as: never "Hold: nothing to do", which would be a guess (#486). */
export const NO_PRICE_LEVEL: Level = {
  state: 'no_price',
  tag: 'Price unavailable',
  title: 'Price unavailable',
  advice: 'No price has been stored for this stock, so its stop and target cannot be checked. Check it by hand.',
  tone: 'grey',
  act: true, // listed under "Act today": its stop and target cannot be checked until someone looks
}

/** A position with no stored stop (or an older server that sent no state): it is not judged on the plan's numbers. */
export const NO_STOP_LEVEL: Level = {
  state: 'no_stop',
  tag: 'Stop unavailable',
  title: 'Stop unavailable',
  advice: 'No stop was stored for this position, so it cannot be checked against one. Check it by hand.',
  tone: 'grey',
  act: true, // listed under "Act today": nobody is watching a stop that does not exist
}
