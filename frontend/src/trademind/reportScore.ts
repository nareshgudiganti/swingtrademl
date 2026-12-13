// Post-release contract item 4 (#935): the Reports score cell says where the latest score was read from, which model and
// day it is, and when it is an old result. Display only: every value is the server's; a missing one says "not recorded".

import type { IdeaReportRow } from '../api/types'

const SOURCE: Record<string, string> = { ledger: 'the score ledger', decision: "the brain's decision" }

const shortDay = (iso: string) =>
  new Date(`${iso}T00:00:00Z`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', timeZone: 'UTC' })

type ScoreSourceFields = Pick<
  IdeaReportRow,
  'latest_score' | 'latest_score_source' | 'latest_score_session' | 'latest_score_model' | 'latest_score_age_sessions' | 'horizon_days'
>

/** One plain line under "entry score to latest score", or null when there is no latest score or the server did not say
 *  (an older server). `old` is true once more trading days have passed than the idea's own horizon: its window is over,
 *  so the result reads "old result". */
export function latestScoreNote(r: ScoreSourceFields): { text: string; old: boolean } | null {
  if (r.latest_score == null || r.latest_score_source === undefined) return null
  const from = r.latest_score_source ? (SOURCE[r.latest_score_source] ?? r.latest_score_source) : 'not recorded'
  const day = r.latest_score_session ? shortDay(r.latest_score_session) : 'day not recorded'
  const model = r.latest_score_model ?? 'model not recorded'
  const old = r.latest_score_age_sessions != null && r.latest_score_age_sessions > r.horizon_days
  return { text: `latest: ${day} · ${model} · from ${from}${old ? ' · old result' : ''}`, old }
}
