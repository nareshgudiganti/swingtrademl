/** Why a stock has no score (#618, #325 P6). The backend sends `no_score_reason: {code, text}` next to a missing
 *  score; the text is already plain English, so a screen shows it as it is. Display only: nothing here decides
 *  whether a stock is scored. `null` means "the backend sent no reason" (an older backend, or the stock has a
 *  score), and the caller keeps whatever wording it had. */

export const NO_SCORE_CODES = [
  'too_little_history',
  'missing_input',
  'stale_bar',
  'missing_bar',
  'no_active_model',
  'not_replayed',
  'not_checked_by_brain',
  'unknown',
] as const

export type NoScoreCode = (typeof NO_SCORE_CODES)[number]

export interface NoScoreReason {
  code: NoScoreCode | string
  text: string
  /** A fact seen next to the missing score, not claimed as its cause. */
  observed?: string
}

export function noScoreText(reason: NoScoreReason | null | undefined): string | null {
  const text = reason?.text?.trim()
  return text ? text : null
}
