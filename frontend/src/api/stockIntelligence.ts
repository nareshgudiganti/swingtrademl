// Shared read contract for stock intelligence (#390 S4). Backend: GET /ml/stock-intelligence[...].
// Owner-only today (members get 403): screens must treat 403 as "not available" and keep their old view.
// Horizons are never merged: each item says its own horizon and source. `actionable` is false for unvalidated research.

export type IntelHorizon = 5 | 10 | 15
export type EvidenceStatus = 'missing' | 'insufficient' | 'unvalidated' | 'available'
export type LifecycleState =
  | 'created'
  | 'pending'
  | 'in_progress'
  | 'completed'
  | 'outcome_recorded'
  | 'insufficient'
  | 'missing_evidence'

export interface IntelModel {
  id: number | null
  name: string | null
  version: string | null
  /** The model's registry role (final, prod, ...); null when the model is not in the registry. */
  role?: string | null
}

export interface IntelProvenance {
  table: string
  id: number
  /** The research-rules version the record was made under, its fingerprint, and when it was scored (#818). */
  research_config?: string
  research_config_sha256?: string
  scored_at?: string | null
  [key: string]: unknown
}

export interface IntelLifecycle {
  state: LifecycleState
  due_session: string | null
  sessions_elapsed: number
  exit_reason?: string | null
  exit_session?: string | null
  gross_return?: number | null
  label?: number | null
  note?: string
  [key: string]: unknown
}

export interface IntelRecord {
  source: 'horizon_record'
  provenance: IntelProvenance
  session_date: string
  horizon_days: IntelHorizon
  decision: string | null
  decision_hidden: boolean
  reason: string | null
  score: number | null
  model: IntelModel
  policy_code: string | null
  plan: { target_pct: number | null; stop_pct: number | null; half_out_pct: number | null } | null
  revision: number
  research_only: boolean
  scan_key: string | null
  input_cutoff: string | null
  due_session: string | null
  evidence_status: EvidenceStatus
  evidence_reason: string | null
  /** D2: set by the server beside evidence from past runs; print it as sent. Absent when none is quoted. */
  research_status?: string
  research_note?: string
  actionable: boolean
  label: string
  /** Sessions between this record's session and the last closed session (0 = the newest session). Absent from an older server. */
  age_sessions?: number
  /** True once more sessions have passed than the record's own horizon: its window is over. A stale record is never a recommendation. */
  stale?: boolean
  lifecycle?: IntelLifecycle | null
  [key: string]: unknown
}

export interface IntelScore {
  source: 'score_ledger'
  ledger_source: string
  provenance: IntelProvenance
  session_date: string
  horizon_days: IntelHorizon
  score: number | null
  status: string
  model: IntelModel
  revision: number
  actionable: false
  label: string
  [key: string]: unknown
}

export interface IntelBrainAssessment {
  source: 'brain_horizon_decision'
  provenance: IntelProvenance
  session_date: string | null
  horizon_days: IntelHorizon
  state: string
  word: string | null
  score: number | null
  model: IntelModel
  evidence_status: EvidenceStatus
  /** D2: set by the server beside evidence from past runs; print it as sent. Absent when none is quoted. */
  research_status?: string
  research_note?: string
  outcome: Record<string, unknown> | null
  actionable: false
  label: string
  /** Same rule as a record: sessions since this assessment's session, and stale once more than its own horizon. */
  age_sessions?: number
  stale?: boolean
  [key: string]: unknown
}

export interface IntelIdentity {
  security_id: number | null
  symbol: string | null
  /** The symbol valid today: the one a link to the stock page uses (differs from `symbol` on the day of a rename). */
  current_symbol?: string | null
  name: string | null
  status: string
  isin?: string | null
}

export interface IntelContext {
  state: 'fresh' | 'stale' | string
  latest_bar_date: string | null
  latest_close: number | null
  latest_closed_session: string | null
  source: string
}

export interface IntelHorizonDetail {
  horizon_days: IntelHorizon
  research_only: boolean
  status: 'recorded' | 'no_record'
  latest: IntelRecord | null
  latest_is_latest_session: boolean
  record_history: IntelRecord[]
  score_history: IntelScore[]
  outcomes: { research_records: IntelRecord[]; brain?: IntelBrainAssessment[] }
  truncated: boolean
  note?: string
  // owner only:
  brain_latest?: IntelBrainAssessment | null
  brain_history?: IntelBrainAssessment[]
  case_memory?: { count: number; source: string; note: string }
}

// Keyed by horizon as a string: '5' | '10' | '15'. Members get only '5'.
export type IntelHorizonMap<T> = Partial<Record<'5' | '10' | '15', T>>

/** Owner only (item 7): price-data quality by part (#771) and the brain's eligibility result (#770), as of `session`.
 *  A part the server could not read is null: the screen says "not available". */
export interface IntelQualityComponent {
  name: string
  score: number
  penalty: number
  ok: boolean
  reason?: string
  details?: string[]
}

export interface IntelDataQuality {
  symbol: string
  as_of: string | null
  score: number
  fresh: boolean
  last_bar_date: string | null
  components: IntelQualityComponent[]
}

export interface IntelEligibility {
  status: 'eligible' | 'not_eligible' | 'not_followed' | 'not_covered'
  reasons: { code: string; text: string }[]
  details: string[]
}

/** #464 step 0 (derived from the corporate-actions block): is a split or bonus step still raw in the stored prices?
 *  "unknown" = it could not be checked; never shown as fine. The other fields are null unless `unadjusted_split`. */
export interface IntelSplitNote {
  state: 'unadjusted_split' | 'ok' | 'unknown'
  ex_date: string | null
  ratio: string | null
  sessions_left: number | null
  text: string | null
}

/** V2-M01-T05 slice 1 (owner only): why there is no stored 5-day score. Absent when a score is on file or on an older server. */
export interface IntelScoreGap {
  code: string
  text: string
  /** A fact seen next to the missing score, NOT claimed as its cause (for example a stale newest price). */
  observed?: string
}

/** One recorded change of a stored daily price bar (V2-M01-T05 slice 2, owner only). Times are India time. */
export interface IntelCorrectionItem {
  /** The bar's day, YYYY-MM-DD. */
  day: string
  /** When the change was recorded, ISO with the India offset. */
  corrected_at: string
  old_close: number
  new_close: number
  close_change_pct: number | null
  old_volume: number
  new_volume: number
}

/** Owner only. 'none_on_record' = none is on record (rows exist only since the table was added): never "none ever". */
export type IntelCorrections =
  | { state: 'none_on_record'; count: 0 }
  | { state: 'changed'; count: number; newest: IntelCorrectionItem | null; items: IntelCorrectionItem[] }

export interface IntelDataChecks {
  /** 'member' = the plan-member version: parts and a one-word result only, no reasons or details. */
  audience?: 'member'
  session: string
  data_quality: IntelDataQuality | null
  eligibility: IntelEligibility | null
  /** Absent on an older server: nothing is said about splits. */
  split_note?: IntelSplitNote | null
  /** Owner only. null = the reason could not be read (not available). */
  score_gap?: IntelScoreGap | null
  /** Owner only. Absent on an older server (nothing is said); null = could not be read (not available). */
  corrections?: IntelCorrections | null
}

/** D24: the profile's plain states, read from stored data only (never computed to fill a gap). */
export interface IntelProfileStates {
  resolved: 'yes'
  coverage: 'covered' | 'not_covered' | 'unknown'
  score: 'available' | 'unavailable'
  freshness: 'fresh' | 'stale' | 'no_prices'
}

export interface IntelMarketContext {
  status: 'available' | 'no_run'
  run_id: number | null
  run_date: string | null
  /** When the nightly run was made (IST, ISO). Absent on an older server. */
  run_at?: string | null
  mode: 'NORMAL' | 'DEFENSIVE' | 'NO_NEW_TRADES' | null
  reason: string | null
  inputs_status?: 'available' | 'unavailable'
  /** A newer daytime check whose market mode is stricter than the night's; null when there is none. */
  stricter_daytime_check?: {
    run_id: number | string
    run_at: string
    mode: 'DEFENSIVE' | 'NO_NEW_TRADES'
    reason: string | null
  } | null
  [key: string]: unknown
}

export interface IntelSectorContext {
  status: 'ranked' | 'no_sector' | 'not_ranked' | 'no_run'
  sector: string | null
  name?: string | null
  rank: number | null
  of_total?: number | null
  rotation?: 'leading' | 'improving' | 'weakening' | 'lagging' | null
  top_n?: number
  gate_on?: boolean
  in_top_sectors: boolean | null
  run_date?: string | null
  note?: string | null
  [key: string]: unknown
}

export interface IntelCorporateActions {
  as_of: string
  status: 'listed' | 'none_known' | 'no_symbol'
  dividend_note: string
  items: {
    kind: string
    ex_date: string
    when: 'upcoming' | 'recent'
    ratio_label: string | null
    detail: string | null
    source: string
    verified: boolean | null
  }[]
  price_history_flags: { kind: string; ex_date: string; text: string; note: string }[]
  price_history_status: 'not_adjusted' | 'no_open_split' | 'unknown'
}

export interface IntelFlows {
  as_of: string
  delivery: {
    status: 'available' | 'stale' | 'missing' | 'no_symbol'
    latest?: { date: string; delivery_pct: number } | null
    average_pct?: number | null
    sessions?: { date: string; delivery_pct: number }[]
  }
  deals: {
    status: 'available' | 'none_in_window' | 'no_symbol'
    feed_status?: 'available' | 'stale' | 'missing'
    window_days?: number
    count?: number
    net_quantity?: number
    deals?: { date: string; kind: string; client: string | null; side: string; quantity: number; price: number }[]
  }
  institutional: {
    status: 'available' | 'stale' | 'missing'
    days: { date: string; fii_net_cr: number | null; dii_net_cr: number | null }[]
  }
}

export interface StockIntelligenceDetail {
  /** Absent on an older server. */
  states?: IntelProfileStates
  identity: IntelIdentity
  context: IntelContext
  window: { since: string; until: string; max_sessions: number; limit_per_list: number }
  horizons: IntelHorizonMap<IntelHorizonDetail>
  limitations: string[]
  audience: 'owner' | 'member'
  /** Owner only. Absent on an older server: the screen then says "not available". */
  data_checks?: IntelDataChecks | null
  /** Absent on an older server: the lines are then left out, not guessed. */
  market_context?: IntelMarketContext | null
  sector?: IntelSectorContext | null
  /** Absent on an older server: the block then says "not available". */
  corporate_actions?: IntelCorporateActions | null
  flows?: IntelFlows | null
}

/** The stored M11 sector ranking of one stock, as of the latest finished brain run (never recomputed, never a guess). */
export interface StoredSector {
  status: 'ranked' | 'not_ranked' | 'no_sector' | 'no_run' | string
  sector: string | null
  name?: string | null
  rank: number | null
  of_total?: number | null
  rotation?: string | null
  in_top_sectors: boolean | null
}

export interface StockIntelligenceRow {
  identity: IntelIdentity
  context: IntelContext
  /** Added to the collection read: the stock's stored sector and rank. Absent on an older server. */
  sector?: StoredSector | null
  horizons: IntelHorizonMap<{
    horizon_days: IntelHorizon
    research_only: boolean
    status: 'recorded' | 'no_record'
    latest: IntelRecord | null
    scores: IntelScore[]
    brain_latest?: IntelBrainAssessment | null
  }>
}

export interface StockIntelligenceCollection {
  as_of: string
  filters: { horizons: number[]; session: string | null; state: string | null }
  total: number
  limit: number
  offset: number
  next_offset: number | null
  universe_capped: boolean
  unresolved_symbols: string[]
  stocks: StockIntelligenceRow[]
  limitations: string[]
  audience: 'owner' | 'member'
}

export interface StockIntelligenceResolve {
  symbol: string
  security_id: number
}

export interface StockIntelligenceQuery {
  horizon?: IntelHorizon[]
  session?: string
  state?: LifecycleState
  limit?: number
  offset?: number
  /** Only these stocks (max 200): one call for a screen's own list. */
  symbol?: string[]
  /** Only these stocks by permanent id (max 200): a holding that knows its id never depends on its symbol. */
  securityId?: number[]
}

export function collectionPath(q: StockIntelligenceQuery = {}): string {
  const p = new URLSearchParams()
  for (const h of q.horizon ?? []) p.append('horizon', String(h))
  if (q.session) p.set('session', q.session)
  if (q.state) p.set('state', q.state)
  if (q.limit !== undefined) p.set('limit', String(q.limit))
  if (q.offset !== undefined) p.set('offset', String(q.offset))
  for (const sym of q.symbol ?? []) p.append('symbol', sym)
  for (const id of q.securityId ?? []) p.append('security_id', String(id))
  const s = p.toString()
  return `/ml/stock-intelligence${s ? `?${s}` : ''}`
}

export function detailPath(securityId: number, opts: { horizon?: IntelHorizon[]; days?: number; limit?: number } = {}): string {
  const p = new URLSearchParams()
  for (const h of opts.horizon ?? []) p.append('horizon', String(h))
  if (opts.days !== undefined) p.set('days', String(opts.days))
  if (opts.limit !== undefined) p.set('limit', String(opts.limit))
  const s = p.toString()
  return `/ml/stock-intelligence/${securityId}${s ? `?${s}` : ''}`
}
