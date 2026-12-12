// How old the brain run on screen is, in trading days: the number of NSE trading days that have fully passed since the
// run's own day without a newer finished run. The brain runs once each evening, so a run from last night is current
// (0 missed); a run whose next evening was skipped is old (1 or more). Uses the server's holiday list when it is
// loaded; otherwise weekdays only (a holiday would then count as a missed day, the cautious way round).

import { expectedSessionsBetween } from './chartSessions'
import { istDay } from './istDay'
import { holidays } from './tradingRules'

function loadedHolidays(): readonly string[] {
  try {
    return holidays()
  } catch {
    return []
  }
}

/** Trading days strictly between the run's day and today (both India dates, YYYY-MM-DD). Never negative. */
export function missedSessions(runDay: string, today: string, holidayList: readonly string[] = loadedHolidays()): number {
  if (!(runDay < today)) return 0
  return expectedSessionsBetween(runDay, today, holidayList).length
}

/** The same for a run's start time (an ISO timestamp) and the moment now. */
export function runMissedSessions(startedAt: string, today: string): number {
  return missedSessions(istDay(startedAt), today)
}
