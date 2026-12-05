// Plain words for two different things that sit side by side on a stock: the model's score and the Brain's plan.
// The score comes from the existing 5-day models; the plan (target, stop, window) is the Brain's own rule, read
// from the server (tradingRules.ts). They have not been tested together, and the score is a ranking, not a chance
// of profit.
import { horizonRule, planDays, stopText, targetText } from './tradingRules'

/** #697: `scoreHorizon` is the idea's own `prediction_horizon_days` (null/undefined = not recorded). */
export const scoreVsPlan = (scoreHorizon?: number | null): string => {
  const plan = `The plan (${targetText()} plan target, ${stopText()} plan stop, up to ${planDays()} trading days) is a separate rule, not a forecast.`
  if (scoreHorizon == null) {
    return `Score horizon not recorded: the record does not say which window the score was trained for. ${plan} The score has not been tested against that plan.`
  }
  let reading = `${scoreHorizon}-day reading`
  try {
    const h = horizonRule(scoreHorizon)
    reading = `${h.horizon}-day reading: how strongly it ranks this stock for a +${h.targetPct}% rise within ${h.max_sessions} trading days`
  } catch {
    // no served rule for this window: keep the plain day count
  }
  return `The score is the model’s ${reading}. ${plan} The score has not been tested against that plan yet, so the plan is not backed by the score’s record.`
}

export const scoreVsPlanShort = (scoreHorizon?: number | null): string =>
  scoreHorizon == null
    ? 'Score horizon not recorded. The plan is a separate rule and has not been tested with the score.'
    : `The plan is a separate rule from the model’s ${scoreHorizon}-day score and has not been tested with it yet.`

/** Kept for callers that have no idea object: says nothing about a window. */
export const SCORE_VS_PLAN_SHORT = scoreVsPlanShort(null)

/**
 * Stock header "Horizon" lines (F3, label only): the forecast window (from the 5-day rule) and the longest hold
 * (from the decision's own horizon_days). A value that is missing gives no line (null): nothing is invented.
 */
export const forecastAndHold = (
  maxHoldDays: number | null | undefined,
  scoreHorizon?: number | null,
): { forecast: string; hold: string | null } => ({
  forecast:
    scoreHorizon == null
      ? 'Score horizon not recorded'
      : `Forecast: ${scoreHorizon} trading days (the window the score looks at)`,
  hold: maxHoldDays ? `Longest hold: up to ${maxHoldDays} trading days (when the plan sells)` : null,
})
