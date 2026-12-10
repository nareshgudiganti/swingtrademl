// Paper Trading Observatory (#284): the shapes the read-only /paper/observatory API returns, and the plain-English
// words the page uses. Simulated paper portfolios only.

import type { RuleLabel } from './paperForward'

export type PaperCause = 'brain_word' | 'risk_gate' | 'account_rule'

export interface PaperModel {
  id: number | null
  name: string | null
  version: string | null
  role: string | null
  train_end: string | null
}

export interface PaperRunMeta {
  id: number
  run_key: string
  rule_version: string
  policy_version: string | null
  research_only: boolean
  horizon_days: number
  prediction_horizon_days: number | null
  holding_period_sessions: number | null
  /** E-d: the time-stop rule this run used, and the v1 rule it is never compared with. Absent on an older server. */
  time_stop?: RuleLabel
  v1_time_stop?: RuleLabel
  model: PaperModel
  run_kind: 'historical' | 'forward' | null
  first_session: string | null
  last_session: string | null
  created_at: string | null
  details_recorded: boolean
  portfolios?: number
  validation_portfolios?: number
}

export interface PaperRuns {
  runs: PaperRunMeta[]
  note?: string
}

export interface PaperCurvePoint {
  date: string
  value: number
  portfolios: number
}

export interface PaperGroup {
  policy: string
  label: string
  portfolios: number
  zero_trade_portfolios: number
  mean_return: number | null
  worst_drawdown: number | null
  mean_drawdown: number | null
  completed_trades: number
  win_rate: number | null
  blocked: Record<PaperCause, number> & { total: number }
  blocked_causes_recorded: boolean
  equity_curve: PaperCurvePoint[]
}

export interface PaperPortfolioRow {
  id: number
  persona_key: string
  setup_key: string
  policy: string
  balance_inr: number
  start_offset: number
  counts_in_comparison: boolean
  final_equity: number
  return: number
  max_drawdown: number
  fills: number
  completed_trades: number
  wins: number
  blocked: Record<PaperCause, number>
  blocked_causes_recorded: boolean
  days: number
}

export interface PaperCounts {
  source: string | null
  counts: Record<string, number> | null
  note?: string
}

export interface PaperRunSummary {
  run: PaperRunMeta
  groups: PaperGroup[]
  portfolios: PaperPortfolioRow[]
  validation_excluded: { id: number; persona_key: string; setup_key: string; policy: string }[]
  starts: number[]
  balances: number[]
  market_mode_coverage: PaperCounts
  provenance_mix: PaperCounts
  limitations: { source: 'run' | 'standard'; items: string[] }
}

export interface PaperRowTrace {
  horizon_record_id: number | null
  rule_ref: string | null
  prediction_id: number | null
  provenance: string | null
}

export interface PaperFill extends PaperRowTrace {
  id: number
  date: string
  security_id: number
  symbol: string
  qty: number
  price: number
  charges: number
  cost: number
}

export interface PaperExit extends PaperRowTrace {
  id: number
  date: string
  security_id: number
  symbol: string
  reason: string
  qty: number
  price: number
  proceeds: number
  stale: boolean
}

export interface PaperBlock extends PaperRowTrace {
  date: string
  seq: number
  security_id: number
  symbol: string
  reason: string
  cause: PaperCause
  cause_recorded: boolean
}

export interface PaperPortfolioDetail {
  portfolio: {
    id: number
    persona_key: string
    setup_key: string
    policy: string
    balance_inr: number
    start_offset: number
    counts_in_comparison: boolean
    max_drawdown: number
  }
  days: { date: string; cash: number; equity: number; halted: boolean; market_mode: string | null; mode_source: string | null }[]
  holdings: { date: string; positions: { security_id: number; symbol: string; qty: number; mark: number; value: number; half_done: boolean; stale: boolean }[] }[]
  fills: PaperFill[]
  exits: PaperExit[]
  blocks: PaperBlock[]
  brain_days: { date: string; banner: string | null; mode_source: string | null; approved: unknown[]; held_back: unknown[]; dropped: unknown }[]
  brain_days_recorded: boolean
  not_applied: string[]
}

export interface PaperFillTrace extends PaperRowTrace {
  fill: { id: number; date: string; security_id: number; symbol: string; qty: number; price: number; cost: number; policy: string; rule_version: string }
  portfolio: { id: number; persona_key: string; setup_key: string; counts_in_comparison: boolean }
  decided_by: 'stored prediction' | 'horizon record' | 'momentum rule' | null
  horizon_record: { id: number; decision: string; session_date: string; horizon_days: number; research_config_version: string; security_id: number } | null
  brain_day: { date: string; banner: string | null; mode_source: string | null; approved_entry: Record<string, unknown> | null } | null
  policy_version: string
  policy_version_recorded: boolean
  model: PaperModel
  run_kind: string | null
}

// ------------------------------------------------------------------------------------------- words

export const PAPER_BANNER = 'Simulated paper portfolios — not real money. Development data results are diagnostics only.'
export const NOT_RECORDED = 'Not recorded for this run'

export const CAUSE_LABEL: Record<PaperCause, string> = {
  brain_word: 'The Brain said no',
  risk_gate: 'The risk check said no',
  account_rule: "The account's own rules",
}

export const PROVENANCE_LABEL: Record<string, string> = {
  original_stored: 'Original prediction, stored at the time',
  unverified: 'Unverified (when it was made is not proven)',
  post_training_replay: 'Replayed after the model was trained',
  reconstructed: 'Reconstructed (never counted as original)',
  forward_paper: 'Forward paper (made day by day)',
}

export const EXIT_LABEL: Record<string, string> = {
  stop: 'Stop loss',
  half_out: 'Sold half (partial profit)',
  target: 'Target reached',
  horizon: 'Time limit reached',
}

export function statisticsNote(starts: number, balances: number): string {
  return (
    'The three groups are the comparison. ' +
    `The ${starts || 3} start days are repeats of the same comparison, and the ${balances || 11} balances are sizing scenarios — ` +
    'this is not 100 independent experiments, so the portfolios are never pooled as separate samples.'
  )
}

export function pctText(x: number | null | undefined, digits = 2): string {
  return x === null || x === undefined ? '—' : `${(x * 100).toFixed(digits)}%`
}

export function inrText(x: number | null | undefined): string {
  return x === null || x === undefined ? '—' : `₹${Math.round(x).toLocaleString('en-IN')}`
}

export function orNotRecorded(x: string | number | null | undefined): string {
  return x === null || x === undefined || x === '' ? NOT_RECORDED : String(x)
}

export function runLabel(r: PaperRunMeta): string {
  const window = r.first_session && r.last_session ? `${r.first_session} to ${r.last_session}` : 'no sessions'
  return `${r.run_key} · ${r.policy_version ?? r.rule_version} · ${window}`
}

export function runKindText(kind: PaperRunMeta['run_kind']): string {
  if (kind === 'historical') return 'Historical replay (past days)'
  if (kind === 'forward') return 'Forward (recorded day by day)'
  return NOT_RECORDED
}

export function countsText(c: PaperCounts, labels: Record<string, string> = {}): string {
  if (!c.counts) return c.note ?? NOT_RECORDED
  const parts = Object.entries(c.counts).map(([k, v]) => `${labels[k] ?? k}: ${v}`)
  return parts.length ? parts.join(' · ') : NOT_RECORDED
}

export const MODE_LABEL: Record<string, string> = {
  recorded: 'Recorded on the day',
  derived: 'Worked out afterwards',
  unknown: 'Unknown (no new buys allowed)',
}

export const DECIDED_BY_LABEL: Record<string, string> = {
  'stored prediction': 'A stored model prediction',
  'horizon record': 'A stored recommendation record',
  'momentum rule': 'The momentum rule (no model)',
}
