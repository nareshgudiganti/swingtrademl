// The fictional "Central Intelligence" dataset every prototype screen reads. Two kinds of shapes:
//  - EXISTING: per-stock intelligence is served to screens as the shipped #390 read contract
//    (frontend/src/api/stockIntelligence.ts, StockIntelligenceDetail). select.ts maps the rows below onto it.
//  - PROPOSED (marked "Contract C-n"): shapes the screens need that no endpoint serves yet. They are listed with the
//    endpoint they imply in docs/design/m4-app-experience-prototype.md. Nothing here is an agreed API.

export type IdeaWord = 'TRADE' | 'WATCH' | 'WAIT' | 'AVOID'
export type HoldingWord = 'HOLD' | 'MONITOR' | 'REDUCE' | 'EXIT'
export type MarketMode = 'NORMAL' | 'DEFENSIVE' | 'NO_NEW_TRADES'
export type Role = 'owner' | 'tester' | 'member' | 'free'
export type Horizon = 5 | 10 | 15

/** One company, one id, whatever any source calls it (M2 #389/#390). */
export interface Security {
  security_id: number
  isin: string
  symbol: string
  name: string
  sector: string
  cap: 'Large' | 'Mid' | 'Small'
  /** Earlier symbols that now point at the same security (renames). */
  former_symbols: string[]
  /** What Groww's export calls it (C-4 matching). */
  broker_name: string
  listed_on: string
}

export type DataSource = 'prices' | 'fundamentals' | 'news'

/** Contract C-1: per stock, per session, how fresh each input was when the day's score was made. */
export interface Freshness {
  prices_as_of: string | null
  fundamentals_as_of: string | null
  news_as_of: string | null
}

/** One stock on one session for one horizon: what the brain said, with its provenance. */
export interface DailyIntel {
  session: string
  security_id: number
  horizon: Horizon
  close: number | null
  change_pct: number | null
  /** 0–1 model score; null when the model could not score the stock (reason in `no_score_reason`). */
  score: number | null
  no_score_reason: string | null
  rank: number | null
  of: number
  word: IdeaWord | null
  /** Plain-English reasons, already written for a non-expert. */
  reasons: string[]
  model_id: string
  research_only: boolean
  missing: DataSource[]
  freshness: Freshness
  /** Data snapshot the score was computed from (M02 snapshot id). */
  snapshot_id: string
}

/** Contract C-2: the market's mode for a session, with the reason in plain words. */
export interface MarketDay {
  session: string
  mode: MarketMode
  reason: string
  index_change_pct: number
  index_feed_late: boolean
}

/** Contract C-5: model registry entry with provenance. */
export interface ModelCard {
  model_id: string
  name: string
  horizon: Horizon
  status: 'in_use' | 'research' | 'retired'
  trained_on: { from: string; to: string }
  recipe_sha: string
  approved: { by: string; on: string } | null
  used_from: string | null
  used_until: string | null
  evidence_id: string
  plain: string
}

/** Contract C-5: what the evidence says about one model, after costs, against a simple baseline. */
export interface Evidence {
  evidence_id: string
  model_id: string
  period: { from: string; to: string }
  picks: number
  needed_picks: number
  hit_rate: number
  avg_return_pct: number
  baseline_avg_return_pct: number
  verdict: 'not_enough_yet' | 'beats_baseline' | 'does_not_beat' | 'research_only'
  note: string
}

/** Contract C-3: a fictional paper (practice) position. Half-out, exit and results are computed from DailyIntel
 *  closes by the trading rules (select.ts), so they can never disagree with the prices. */
export interface PaperPosition {
  id: string
  user: Role
  security_id: number
  entry_session: string
  qty: number
}

/** Contract C-4: one row of an imported Groww holdings file and how it matched a security. */
export interface BrokerHolding {
  id: string
  broker_name: string
  broker_symbol: string
  isin: string | null
  qty: number
  avg_price: number
  match: { security_id: number; how: 'isin' | 'former_symbol' | 'name_needs_confirm' } | { security_id: null; how: 'unmatched' }
}

export interface WatchItem {
  user: Role
  security_id: number
  added_session: string
  note: string
}

/** Contract C-6: data feeds and jobs for Admin. */
export interface FeedStatus {
  source: DataSource | 'index'
  last_ok: string
  expected_by: string
  state: 'fresh' | 'late' | 'failed'
  covers: string
}

export interface JobRun {
  job: string
  plain: string
  last_run: string
  result: 'ok' | 'failed' | 'skipped'
  note: string
}

export interface Switch {
  id: string
  label: string
  on: boolean
  who_can_change: string
}

export interface AuditEntry {
  at: string
  who: string
  what: string
}

export interface PersonRow {
  user: Role
  display: string
  plan: 'Owner' | 'Pro' | 'Free' | 'Tester'
  joined: string
}

export interface CentralIntel {
  generated_note: string
  sessions: string[]
  holidays: string[]
  securities: Security[]
  intel: DailyIntel[]
  market: MarketDay[]
  models: ModelCard[]
  evidence: Evidence[]
  positions: PaperPosition[]
  starting_cash: number
  groww: BrokerHolding[]
  groww_imported_at: string
  watchlist: WatchItem[]
  feeds: FeedStatus[]
  jobs: JobRun[]
  switches: Switch[]
  audit: AuditEntry[]
  people: PersonRow[]
}
