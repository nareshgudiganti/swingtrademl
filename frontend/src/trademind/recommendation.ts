// #697: one place that decides whether a Brain idea may be shown as a recommendation.
// Actionability comes ONLY from the server's `recommendation.actionable`, never from the word (TRADE).
// A missing `recommendation` (older server) is NOT actionable: the safe default.
import type { BrainDecision, IdeaRecommendation } from '../api/types'

type Rec = { kind?: string; recommendation?: IdeaRecommendation | null }

export const EXPERIMENT_LABEL = 'Research experiment: not a recommendation'
/** The short form, shown beside a WATCH / WAIT / AVOID word (or alone in place of an unapproved TRADE). */
export const RESEARCH_ONLY = 'Research only'
const UNKNOWN_REASON = 'This idea has not been checked against an approved model, so it is not a recommendation.'

/** A holding is tracked, not recommended: it is never gated. */
export const isHolding = (d: Rec): boolean => d.kind === 'holding' || d.recommendation?.status === 'not_applicable'

/** True only when the server says the idea is an actionable recommendation. Holdings are not ideas, so not gated. */
export function isActionable(d: Rec): boolean {
  if (isHolding(d)) return true
  return d.recommendation?.actionable === true
}

/** True for an idea that must be LABELLED a research experiment. A validated WATCH / WAIT / AVOID idea is not one,
 *  though it is not actionable either: buy, approve and quantity go by `isActionable`, never by this. */
export const isExperiment = (d: Rec): boolean => !isHolding(d) && d.recommendation?.status !== 'recommendation'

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

const wordInForce = (d: { word: string; overruled_word?: string | null }): string => d.overruled_word ?? d.word

/** A new buy: an idea whose word in force is TRADE and that the server calls actionable. */
export const isBuyIdea = (d: BrainDecision): boolean => d.kind === 'idea' && wordInForce(d) === 'TRADE' && isActionable(d)

/** The Brain says TRADE, but this is not a recommendation: no screen may call it a buy. */
export const isExperimentTrade = (d: BrainDecision): boolean => d.kind === 'idea' && wordInForce(d) === 'TRADE' && !isActionable(d)

/** What a bare stored word is shown as: a TRADE the server does not call actionable is an EXPERIMENT. */
export const gatedWord = (word: string, rec: IdeaRecommendation | null | undefined): string =>
  word === 'TRADE' && rec?.actionable !== true ? 'EXPERIMENT' : word

/** The Brain's practice strategy (backend services/brain_golive/shadow.py). Version 1 signals carry no recommendation. */
const BRAIN_STRATEGY = 'TradeMind brain'

/** True for a stored Brain signal that is not an actionable recommendation. Version 1 signals are never gated. */
export function isResearchSignal(s: { strategy_name?: string; recommendation?: IdeaRecommendation | null }): boolean {
  if (s.recommendation) return s.recommendation.actionable !== true
  return s.strategy_name === BRAIN_STRATEGY
}
