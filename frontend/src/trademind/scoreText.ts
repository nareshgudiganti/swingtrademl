// ux10: one place that turns the model score into words. The score (the API's `confidence`, 0-1) only ranks
// stocks against each other on the same day. It is NOT a chance of profit: in the trial data the 70+ group
// reached +8% only about 1 time in 8. So it is never shown with a % sign or called a chance.
// Where the day's other ideas are known it is shown as a place in the ranking ("Rank 3 of 12 today");
// otherwise as a plain number with a reminder of what it is not.
//
// The calibrated estimate in honest.tsx (`honest_score.honest_chance`) is a real measured chance and is
// not handled here.

/** The short hint shown wherever the score appears. */
export const SCORE_HINT = "A ranking among today's ideas, not a chance of making money."

/** What the bare number is not, for places where no ranking is available. */
export const SCORE_NOTE = 'a ranking number, not a chance of profit'

/** The score as a whole number from 0 to 100, or null when there is none. */
export function scorePoints(score: number | null | undefined): number | null {
  if (score == null || !Number.isFinite(score)) return null
  // Same rule as the server text (Python round(x * 100), half to even, on the same double): 0.845 is 84, not 85.
  const v = Math.max(0, Math.min(1, score)) * 100
  const floor = Math.floor(v)
  const rest = v - floor
  if (rest < 0.5) return floor
  if (rest > 0.5) return floor + 1
  return floor % 2 === 0 ? floor : floor + 1
}

/** Change between two 0-1 scores in points: the difference of the two numbers shown on screen. */
export function scoreMove(from: number | null | undefined, to: number | null | undefined): number | null {
  const a = scorePoints(from)
  const b = scorePoints(to)
  return a === null || b === null ? null : b - a
}

/** The model's own score (0-1) for a version 1 signal row. A version 1 EXIT stores `confidence` as `1 - score`
 *  (conviction in getting out), so the score is read from `features.probability` (or the row's `model_score`),
 *  which every version 1 signal carries. A row without it (brain signals, older rows) keeps its confidence. */
export function signalScore(s: {
  confidence: number | null
  model_score?: number | null
  features?: { probability?: number } | null
}): number | null {
  for (const own of [s.features?.probability, s.model_score]) {
    if (typeof own === 'number' && Number.isFinite(own)) return own
  }
  return s.confidence
}

/** What a brain decision's `confidence` is worth showing as: the model score when `score_source` says it is one
 *  ("model" or "combined"), null ("no score") when the source is empty, because then it is another opinion's
 *  conviction, not a score. An older backend that does not send `score_source` keeps its number as before. */
export function decisionScore(d: { confidence: number | null; score_source?: string | null }): number | null {
  if (d.score_source === undefined) return d.confidence
  return d.score_source === 'model' || d.score_source === 'combined' ? d.confidence : null
}

/** A 0-1 ranking score as the 0-100 number the rest of the app uses: "84 out of 100". "—" when there is none. */
export function scoreOutOf100(score: number | null | undefined): string {
  const p = scorePoints(score)
  return p === null ? '—' : `${p} out of 100`
}

export type ScoreRank = { rank: number; of: number }

/** Place of `score` among the day's scores (highest = 1; equal scores share a place). Null if `score` is not
 *  one of them. */
export function scoreRank(score: number | null | undefined, dayScores: readonly (number | null | undefined)[]): ScoreRank | null {
  if (score == null || !Number.isFinite(score)) return null
  const scores = dayScores.filter((s): s is number => s != null && Number.isFinite(s))
  if (!scores.includes(score)) return null
  return { rank: 1 + scores.filter((s) => s > score).length, of: scores.length }
}

/** "Rank 3 of 12 today". */
export const rankText = (r: ScoreRank): string => `Rank ${r.rank} of ${r.of} today`

/** Short label: the rank when the day's scores are given and include this one, else "Model score 72".
 *  "—" when there is no score. */
export function scoreLabel(score: number | null | undefined, dayScores?: readonly (number | null | undefined)[]): string {
  const r = dayScores ? scoreRank(score, dayScores) : null
  if (r) return rankText(r)
  const p = scorePoints(score)
  return p == null ? '—' : `Model score ${p}`
}

/** Longer label for sentences and detail rows: says what the number is not when no rank is available. */
export function scoreLabelLong(score: number | null | undefined, dayScores?: readonly (number | null | undefined)[]): string {
  const r = dayScores ? scoreRank(score, dayScores) : null
  if (r) return `${rankText(r)} by model score`
  const p = scorePoints(score)
  return p == null ? 'No model score' : `Model score ${p} (${SCORE_NOTE})`
}

/** A score band from the API ("70%-80%", "60-70%", "80%+") without the % sign: "70-80", "60-70", "80+". */
export const scoreBandText = (band: string): string => band.replace(/%/g, '').trim()

// "model scores this stock 72%", "(ml_main) scores this stock 72%", "Model score 72%", "scored 72%",
// "scored 70% to 80%", "buy level of 60%", "buy level to 70%", "buy level is 60%", "buy level 60%": a raw
// model score written as a percentage by the brain's stored lines (the brain itself is frozen, so the % is taken off on screen).
const RAW_SCORE_PCT =
  /\b(model scores?(?: this stock)?|scores this stock|model score|scored|buy level(?: of| to| is)?) (\d+(?:\.\d+)?)%(?: to (\d+(?:\.\d+)?)%)?/gi

/** A stored brain line with any raw model score written without its % sign (it is a ranking, not a
 *  chance). Measured hit rates and calibrated chances in the same line are left as they are. */
export function withoutScorePercent(line: string): string {
  return line.replace(RAW_SCORE_PCT, (_m, lead: string, a: string, b?: string) =>
    b ? `${lead} ${a} to ${b}` : `${lead} ${a}`,
  )
}

/** A holding's one-line read from the server (`action_label`, e.g. "Still bullish (72% today) — …" or
 *  "Confidence easing (80% → 70%) today — …") with the model score shown as a plain number:
 *  "Still bullish (model score 72 today) — …", "Model score easing (80 → 70) today — …". */
export function actionLabelText(label: string): string {
  return label
    .replace(/\bConfidence easing \((\d+)% → (\d+)%\)/g, 'Model score easing ($1 → $2)')
    .replace(/\((\d+|\?)% today\)/g, '(model score $1 today)')
}
