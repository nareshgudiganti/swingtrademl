// Daily forward observation (#284): the shapes the /paper/observatory/forward API returns, and the plain words used.

/** E-d: one time-stop rule in words ("15 sessions (brain-plan:v1)", "30 calendar days (v1)"). */
export interface RuleLabel { rule_version: string | null; kind: 'sessions' | 'calendar_days'; value: number | null; text: string }
/** E-d: the rules of one run (server: services/paper_rule_labels.py). */
export interface RulesBlock {
  this_run: RuleLabel; v1: RuleLabel; versions: string[]; mixed: boolean; note: string
  not_applied: string[]; not_applied_recorded: boolean
}

export interface ForwardRun { run_key: string; active: boolean; model: string; start_session: string; planned_sessions: number }
export interface ForwardRuns { runs: ForwardRun[]; note?: string }

export interface ForwardGroup {
  policy: string; label: string; portfolios: number; day_return: number | null; total_return: number | null
  open_trades: number; completed_trades: number; split_affected?: boolean
}
export interface ForwardPortfolio {
  id: number; persona_key: string; policy: string; balance_inr: number; counts_in_comparison: boolean
  cash: number; equity: number; day_return: number; total_return: number; open_trades: number; completed_trades: number
  split_affected?: boolean
}
export interface ForwardCheck { session_date?: string; name: string; component: string; expected: string; actual: string; passed?: boolean }
export interface ForwardToday {
  run_key: string; run_id: number | null; active: boolean; model: string; start_session: string; stocks: number
  prediction_horizon_days?: number | null; holding_sessions?: number | null
  observation_day: number; planned_sessions: number; provisional: boolean; late_days: number
  last_job: { session_date: string; status: string; reason: string; runtime_s: number | null } | null
  figures_as_of: string | null; market_mode: string | null; mode_source: string | null
  availability: Partial<Record<'data' | 'model' | 'brain', { ok: boolean; detail: string }>> | null
  groups: ForwardGroup[]; portfolios: ForwardPortfolio[]
  benchmark: {
    symbol: string; available: boolean; note?: string; assumed_cost: number
    day_return?: number; total_return?: number; total_return_after_cost?: number
  }
  failed_checks: ForwardCheck[]; unreviewed_days: string[]
  split_warnings: { date: string; stocks: string; portfolios: string[] }[]
  latest_closed_session?: string; pending_days?: string[]
  coverage?: {
    declared: number; eligible: number; scored_latest: number | null
    eligible_coverage: number | null; overall_coverage: number | null
    missing_eligible_scores: string[]; not_eligible: { symbol: string; reason: string }[]
  }
  evidence?: { genuine_complete: number; genuine_incomplete: number; reconstructed: number }
  plan?: { version: string; target: number; stop: number; half_out: number | null; horizon_sessions: number } | null
  /** E-d: absent on an older server. */
  rules?: RulesBlock | null
}

export type ReviewStatus = 'not_reviewed' | 'reviewed' | 'issue' | 'follow_up'
export interface ForwardReview { status: ReviewStatus; comment: string; issue_ref: string }
export interface ForwardDays { days: { date: string; status: string; failed_checks: number; review_status: ReviewStatus; inputs_complete?: boolean | null }[] }

interface Row { portfolio: string; policy: string; symbol: string }
export interface ForwardDay {
  date: string; status: string; reason: string; market_mode: string | null; mode_source: string | null
  data?: { inputs_complete?: boolean } | null
  decisions: { scope: string; symbol: string; score: number; block_reason: string | null; provenance: string | null }[]
  opened: (Row & { qty: number; price: number; cost: number })[]
  closed: (Row & { reason: string; qty: number; price: number; proceeds: number })[]
  held_back: (Row & { reason: string })[]
  portfolios: ForwardPortfolio[]
  checks: ForwardCheck[]
  review: ForwardReview
}

/** The kind of evidence a processed day is: when it was made, and whether every input was there. */
export function evidenceText(status: string, inputsComplete?: boolean | null): string {
  if (status === 'late') return 'Rebuilt afterwards: never counted as genuine evidence'
  if (status !== 'complete') return STATUS_LABEL[status] ?? status
  return inputsComplete === false ? 'Genuine, made on the day, but some inputs were missing' : 'Genuine, made on the day, all inputs there'
}

export const STATUS_LABEL: Record<string, string> = {
  complete: 'Done on the day',
  late: 'Done late (rebuilt afterwards)',
  incomplete: 'Not done: data missing',
  failed: 'Failed',
}

export const REVIEW_LABEL: Record<ReviewStatus, string> = {
  not_reviewed: 'Not reviewed',
  reviewed: 'Reviewed',
  issue: 'Issue identified',
  follow_up: 'Follow-up required',
}

export const CHECK_LABEL: Record<string, string> = {
  prices_present: 'All prices are present',
  model_scores_present: 'The model has scores',
  market_mode_known: 'The market mode is known',
  brain_ran: 'The Brain ran',
  brain_modules: 'No Brain part used its fallback',
  accounting: 'The money adds up',
  no_split_suspected: 'No sign of a share split or bonus',
  customer_tables_unchanged: 'Real app records untouched',
  no_duplicate_rows: 'Nothing is recorded twice',
  fills_traced: 'Every buy has a recorded reason',
  portfolios_separate: 'Portfolios are kept apart',
  prices_fresh: 'Prices are new, not copied',
}

export const scopeLabel = (scope: string) =>
  scope === 'momentum' ? 'Momentum' : scope === 'model_only' ? 'Model only' : `Brain (${scope})`

const BLOCK_WORDS: Record<string, string> = {
  no_new_trades: 'The market mode allowed no new buys',
  drawdown_halt: 'Buying is stopped: the portfolio fell too far from its peak',
  already_held: 'Already held',
  stop_cooldown: 'Sold at a loss too recently to buy again',
  no_free_slot: 'No free place for another stock',
  no_price: 'No price that day',
  cap_tier_unknown: 'Company size not known',
  cap_tier: 'This account size does not buy companies of this size',
  price_above_ladder_limit: 'One share costs too much for this account size',
  sector_cap: 'Too much already in this industry',
  liquidity_unknown: 'How easily it trades is not known',
  liquidity: 'Does not trade enough',
  insufficient_cash: 'Not enough cash',
  avoid: 'On the avoid list',
  brain_word: 'The Brain said no',
  risk_gate: 'The risk check said no',
}

/** A stored ledger reason in plain words. An unknown code is shown as stored, never guessed. */
export function reasonText(reason: string | null): string {
  if (!reason) return '—'
  const parts = reason.replace(/^held_back: /, '').split(': ')
  const words = BLOCK_WORDS[parts[0] ?? '']
  if (!words) return reason
  return parts.length > 1 ? `${words} (${parts.slice(1).join(': ')})` : words
}

export const FORWARD_CAVEATS = [
  'Momentum and Model only ignore the market mode, so they are looser than the app. The Brain does not.',
]

/** Said only when the model looks over a different number of days than the plan holds, from the stored run. */
export function horizonCaveat(predicts?: number | null, holds?: number | null): string | null {
  if (!predicts || !holds || predicts === holds) return null
  return `The model looks ${predicts} trading days ahead; the trading plan holds up to ${holds}. They do not ask the same question.`
}
