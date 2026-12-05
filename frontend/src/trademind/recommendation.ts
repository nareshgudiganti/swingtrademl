// #697: one place that decides whether a Brain idea may be shown as a recommendation.
// Actionability comes ONLY from the server's `recommendation.actionable`, never from the word (TRADE).
// A missing `recommendation` (older server) is NOT actionable: the safe default.
import type { BrainDecision, IdeaRecommendation } from '../api/types'

type Rec = { kind?: string; recommendation?: IdeaRecommendation | null }

export const EXPERIMENT_LABEL = 'Research experiment: not a recommendation'
const UNKNOWN_REASON = 'This idea has not been checked against an approved model, so it is not a recommendation.'

/** A holding is tracked, not recommended: it is never gated. */
export const isHolding = (d: Rec): boolean => d.kind === 'holding' || d.recommendation?.status === 'not_applicable'

/** True only when the server says the idea is an actionable recommendation. Holdings are not ideas, so not gated. */
export function isActionable(d: Rec): boolean {
  if (isHolding(d)) return true
  return d.recommendation?.actionable === true
}

/** True for an idea that must show as an experiment (no action, no size). */
export const isExperiment = (d: Rec): boolean => !isActionable(d)

/** The plain label plus the first reason's text. */
export function experimentNote(d: Rec): { label: string; reason: string } {
  return { label: EXPERIMENT_LABEL, reason: d.recommendation?.reasons?.[0]?.text || UNKNOWN_REASON }
}

/** The score's horizon from the data: a number, or null when unknown (older server, or not recorded). */
export const predictionHorizon = (d: Pick<BrainDecision, 'prediction_horizon_days'>): number | null =>
  typeof d.prediction_horizon_days === 'number' ? d.prediction_horizon_days : null

/** The plan's window: `plan_horizon_days`, else the older `horizon_days`. */
export const planHorizon = (d: Pick<BrainDecision, 'horizon_days' | 'plan_horizon_days'>): number | null =>
  d.plan_horizon_days ?? d.horizon_days ?? null
