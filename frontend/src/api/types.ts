// Mirrors the Pydantic schemas in backend/src/swing_trade_ml/schemas/__init__.py.
// Kept hand-written rather than generated so the dashboard depends on a stable
// subset of the API rather than on every field the backend happens to expose.

export type TradingMode = 'paper' | 'live'
export type SignalType = 'BUY' | 'SELL' | 'HOLD' | 'EXIT'

export interface CurrentUser {
  id: number
  username: string
  email: string | null
  auth_provider: 'local' | 'google'
  is_superuser: boolean
  role: 'owner' | 'tester' | 'member'
  plan: PlanKey
}

// ------------------------------------------------------------------ plans --

export type PlanKey = 'free' | 'pro'

/** GET /me/plan: what the signed-in person may see. `unrestricted` means the
 * whole app: the owner (unless previewing a plan), or anyone while plans are
 * switched off — `plan` is then "owner" or "all". */
export interface MyPlan {
  plan: PlanKey | 'owner' | 'all'
  unrestricted: boolean
  can_manage_plans: boolean
  /** The real Zerodha account (My Holdings) is private to named people. */
  can_see_real_account: boolean
  plans_enabled: boolean
  brain_enabled: boolean
  previewing: boolean
  features: string[]
  limits: Partial<PlanLimits>
}

export interface PlanLimits {
  picks_per_day: number
  allowed_cap_tiers: string[]
  history_days: number
}

export interface PlanConfig {
  key: PlanKey
  name: string
  features: Record<string, boolean>
  limits: PlanLimits
}

export interface PlanCatalogue {
  features: { key: string; label: string; group: string; description: string }[]
  limits: { key: keyof PlanLimits; label: string; description: string; kind: 'int' | 'tiers' }[]
  cap_tiers: string[]
  base_model: string
}

export interface AdminUser {
  id: number
  username: string
  email: string | null
  auth_provider: string
  is_active: boolean
  is_owner: boolean
  plan: PlanKey
  last_login_at: string | null
}

export interface PlanPick {
  symbol: string
  name: string | null
  cap_tier: string
  strategy_name: string
  price: number | null
  confidence: number | null
  stop_loss: number | null
  take_profit: number | null
  horizon_days: number | null
  reason: string | null
  generated_at: string
}

export interface TopPick extends PlanPick {
  suggested_allocation_inr: number
  suggested_quantity: number
}

export interface KiteLoginResponse {
  login_url: string
  instructions: string
}

export interface SystemStatus {
  app: string
  environment: string
  trading_mode: TradingMode
  live_trading_enabled: boolean
  /** The TradeMind brain is switched on (BRAIN_ENABLED); its page shows only then. */
  brain_enabled?: boolean
  paper_tester_enabled?: boolean
  broker_authenticated: boolean
  scheduler_running: boolean
  scheduled_jobs: ScheduledJob[]
  telegram_enabled: boolean
  active_model: string | null
  /** Every active model, one per company size, as name:version (sorted). */
  active_models?: string[]
  watchlist_size: number
  active_strategies: number
  /** The bot's own book only. Never includes Testing or real holdings. Null for a tester (not their book). */
  open_positions: number | null
  /** Open positions per book, never summed: bot, testing (practice), real (Zerodha holdings).
   *  Only the books this caller may see: real for the real-account owner, testing alone for a tester. */
  open_positions_by_book?: { bot?: number; testing?: number; real?: number }
  latest_candle_date: string | null
  last_scan_at: string | null
  last_scan_result: {
    ts: string
    strategies_run: number
    instruments_evaluated: number
    signals_generated: number
    buys: number
    exits: number
    executed: number
    errors: number
    /** `reason` is null for a tester: it quotes the bot's own positions and cash (issue #374). */
    blocked?: { rule: string; count: number; reason: string | null }[] | null
    /** #316: 'waiting' = the session's candles had not arrived, so the strategies did not run. */
    status?: 'not_started' | 'waiting' | 'running' | 'partial' | 'complete' | 'interrupted' | 'gave_up'
    /** Jobs held until the scan finishes: brain nightly, brain daily check, daily summary. */
    followups?: Record<string, 'deferred' | 'running' | 'done' | 'skipped'>
    attempts?: number
    target_session?: string
    missing_count?: number
    missing_symbols?: string[]
    waiting_reason?: string | null
  } | null
  status_level: 'ok' | 'warning'
  status_message: string
}

export interface ScheduledJob {
  id: string
  name: string
  trigger: string
  next_run: string | null
}

/** One book checked by GET /portfolio/health. Books are never added together. */
export type HealthBook = 'bot' | 'tester' | 'real'

export interface HealthIssue {
  kind: 'no_stop' | 'stop_too_far' | 'stock_too_big' | 'sector_too_big' | 'two_in_one_sector' | 'results_soon' | 'past_plan'
  symbols: string[]
  /** One short plain sentence. */
  title: string
  /** The numbers and the rule, shown on tap. */
  detail: string
}

/** Read-only warnings about one book's holdings (services/holdings_health.py). */
export interface HoldingsHealth {
  book: HealthBook
  book_label: string
  is_real_money: boolean
  account_value: number
  account_value_basis: string
  holdings_checked: number
  rules: string[]
  results_checked: boolean
  notes: string[]
  issues: HealthIssue[]
  checked_at: string
}

/** One best or worst finished trade, as the server names it. */
export interface ClosedExtreme {
  symbol: string
  net: number
}

/** The finished-trade scoreboard, worked out ONCE on the server (post-release contract section 3): a win is a net result
 *  after charges above zero; a zero trade is not a win. `win_rate_pct` is 0-100, or null when nothing has finished (never
 *  0 for "no data"). The screens only format it. */
export interface ClosedBlock {
  count: number
  wins: number
  losses: number
  win_rate_pct: number | null
  net: number
  avg_win: number | null
  avg_loss: number | null
  best: ClosedExtreme | null
  worst: ClosedExtreme | null
}

export interface PortfolioSummary {
  mode: TradingMode
  // The date these figures are measured from (the current paper trial), or
  // null when they really are all-time. Everything below is scoped to it, so
  // the UI has to say so rather than implying a lifetime record.
  measured_since: string | null
  starting_capital: number
  total_value: number
  cash: number
  holdings_value: number
  realized_pnl: number
  unrealized_pnl: number
  total_pnl: number
  /** Profit measured against everything put into trades (open and every closed one), worked out by the server. Null when nothing was invested. Present for the testing book. */
  total_pnl_pct?: number | null
  total_cost?: number
  total_return_pct: number
  /** Money the owner added to the paper account since these figures began (never counted as profit). */
  money_added?: number
  /** Starting money plus every top-up: what total_return_pct is measured against. */
  money_in?: number
  /** How the bot itself did, with the size and timing of top-ups taken out. */
  time_weighted_return_pct?: number
  /** Absent on an older server: the scoreboard then says "Not available" and nothing is worked out here. */
  closed?: ClosedBlock | null
  open_positions: number
  total_trades: number
  winning_trades: number
  losing_trades: number
  win_rate: number
  avg_win: number
  avg_loss: number
  profit_factor: number
  avg_holding_days: number
  expectancy: number
  total_charges: number
  max_drawdown_pct: number
  /** Set when max_drawdown_pct also covers the old record from before the clean trial. */
  max_drawdown_label?: string | null
  /** The clean trial's own worst fall (only present with the label above). */
  max_drawdown_since_trial_pct?: number
  current_drawdown_pct: number
  day_pnl: number
  day_pnl_pct: number
  sharpe_ratio: number
  sortino_ratio: number
  top_movers: { symbol: string; pnl: number; pnl_pct: number }[]
}

// Real Zerodha equity holdings — a direct pass-through from Kite, not
// anything the bot tracks or predicts. Distinct from DetailedPosition,
// which is the bot's own paper-mode trades and knows nothing about
// anything bought manually in the real account.
export interface Holding {
  symbol: string
  exchange: string
  quantity: number
  average_price: number
  last_price: number
  close_price: number | null
  pnl: number
  day_change: number | null
  day_change_percentage: number | null
}

/** Day-by-day strength score for one stock (held or not). Missing days are absent. */
/** One score reading in a server `change` (post-release contract item 2): the day, the 0-1 score and its model. */
export interface ScoreReading {
  date: string
  score: number
  model: string | null
}

/** The change between the last two readings, worked out on the server (never across a model switch). `points` is a whole
 *  number, null unless `state` is "ok". */
export interface ScoreChange {
  state: 'ok' | 'new_model' | 'no_previous' | 'no_score'
  points: number | null
  from: ScoreReading | null
  to: ScoreReading | null
}

/** The server's reading of the last 5 points of the latest model: up N days in a row, up/down N points over K days,
 *  steady, or null (fewer than 2 points). */
export interface ScoreTrend {
  kind: 'up_days' | 'delta_up' | 'delta_down' | 'steady' | null
  days: number | null
  points: number | null
}

export interface StockScoreTrail {
  symbol: string
  score_trail: { date: string; score: number; band: 'strong' | 'easing' | 'weak'; model_version: string | null }[]
  score_band: 'strong' | 'easing' | 'weak' | null
  last_score: number | null
  /** Absent on an older server: the screen then shows no move and works none out. */
  change?: ScoreChange | null
  trend?: ScoreTrend | null
}

/** The brain's own score for one stock, one point per Indian day (GET /brain/score-trail/{symbol}). */
export interface BrainScoreTrail {
  symbol: string
  score_trail: { date: string; score: number; model_version: string | null }[]
  change?: ScoreChange | null
  trend?: ScoreTrend | null
}

/** M2: what the brain stored when it chose the stock. `recorded: false` = not recorded (never re-derived). */
export interface PositionEntryDecision {
  recorded: boolean
  word: string | null
  /** 0-1; null when the stored number was not a real score. */
  score: number | null
  model_version: string | null
  why_not: { kind: string; text: string; detail: string | null }[]
  /** The brain run's day (YYYY-MM-DD) the decision was stored on. */
  session: string | null
}

/** C4: where a position stands against its OWN stored stop and target (server: services/position_state.py).
 *  Percentages are relative to the entry price. `*_basis` is "missing" when the position stored no stop or target: that level is
 *  null and the screen says "unavailable" (the plan's numbers are never substituted). Absent on an older server. */
export interface PositionState {
  state:
    | 'stop'
    | 'near_stop'
    | 'target'
    | 'near_target'
    | 'half'
    | 'near_half'
    | 'watch'
    | 'hold'
    | 'no_stop'
    | 'no_price'
  stop_basis: 'stored' | 'missing'
  target_basis: 'stored' | 'missing'
  stop_pct: number | null
  half_pct: number | null
  target_pct: number | null
  near_pts: number
  stop_price?: number | null
  half_price?: number | null
  target_price?: number | null
}

export interface DetailedPosition {
  /** M2: the decision stored at entry. Absent on an older server. */
  entry_decision?: PositionEntryDecision
  /** M2: today's ledger score (0-1), its session, and the change in points since the previous session. */
  score_now?: number | null
  score_now_session?: string | null
  score_change?: number | null
  score_prev_session?: string | null
  /** The model of today's score; a change is shown only when it matches the previous reading's model. */
  score_now_model?: string | null
  /** 'new_model' = the model changed between the two readings, so no change is given. */
  score_change_state?: 'ok' | 'no_previous' | 'new_model' | 'no_score'
  id: number
  symbol: string
  /** The permanent stock id of the position's instrument; null when not linked. Absent from an older server. */
  security_id?: number | null
  name: string | null
  quantity: number
  entry_price: number
  /** Null for a position nobody has priced yet (#281): never the entry price standing in. */
  current_price: number | null
  /** False for a position nobody has priced yet. Absent from an older server, which means priced. */
  has_price?: boolean
  price_status?: 'ok' | 'none'
  /** When the latest quote for the stock was taken (ISO, UTC); null or absent when unknown. */
  price_as_of?: string | null
  invested: number
  /** For an unpriced position this is its cost, so totals keep it; the screen shows "Price unavailable". */
  current_value: number
  unrealized_pnl: number | null
  unrealized_pnl_pct: number | null
  // Today's move only — vs. yesterday's close, or vs. entry price if bought
  // today. Null when there's no previous close to compare against yet
  // (brand-new symbol, no history).
  day_pnl: number | null
  stop_loss: number | null
  take_profit: number | null
  /** C4: the state against the position's own stored stop and target. Absent on an older server. */
  position_state?: PositionState
  entry_at: string
  holding_days: number
  strategy_id: number | null
  strategy_name: string | null
  cap_tier: string | null
  sector?: string | null
  entry_confidence: number | null
  last_confidence: number | null
  /** One entry per day with a real reading, oldest first. Missing days are absent. */
  score_trail?: { date: string; score: number; band: 'strong' | 'easing' | 'weak'; model_version: string | null }[]
  score_band?: 'strong' | 'easing' | 'weak' | null
  /** True for a brain-owned position: the score is the day-by-day trail only (entry/last numbers are not the same kind). */
  score_from_trail?: boolean
  horizon_days: number | null
  action_code: 'exit' | 'alert' | 'weak' | 'dip' | 'bullish' | 'hold'
  action_label: string
  /** Trading day of the trade: bought Monday, Thursday is day 4. */
  day_number?: number
  /** A trade is planned to finish within this many trading days (15). */
  trade_limit_days?: number
  /** "SELL review required" or "Exit check unavailable"; absent when nothing needs saying. */
  sell_status?: string | null
  book_label?: string
  /** One word on what to do today. Display only. */
  suggestion?: 'SELL' | 'SELL_PARTIALLY' | 'WATCH' | 'HOLD'
  suggestion_reason?: string
}

export interface LatestSignal {
  /** #697: set on Brain signals only (their quantity is then null unless actionable). */
  recommendation?: IdeaRecommendation | null
  id: number
  symbol: string
  name: string | null
  signal: SignalType
  price: number
  confidence: number | null
  quantity: number | null
  stop_loss: number | null
  take_profit: number | null
  reason: string | null
  executed: boolean
  advisory_only: boolean
  rejection_reason: string | null
  generated_at: string
}

// Shape returned by GET /strategies/{id}/signals — every signal from a scan
// (BUY/HOLD/EXIT alike), symbol-resolved. Distinct from LatestSignal, which
// is the cross-strategy "recent actionable signals" feed and excludes HOLD.
// One row per symbol, deduped to its single most recent signal, kept only
// when that signal is still BUY — see GET /signals/buy-list. If it's on this
// list, it's a fresh, currently-valid entry candidate, full stop.
export interface BuyListRow {
  symbol: string
  name: string | null
  strategy_name: string
  price: number
  confidence: number | null
  stop_loss: number | null
  take_profit: number | null
  reason: string | null
  generated_at: string
}

// Note: named TrackRecordSignal, not ScanResult, because ScanResult is
// already taken (below) by the /strategies/scan-all response shape — this
// is the per-signal row behind the "Scan Results" tab (see
// docs/superpowers/specs/2026-09-12-signal-track-record-design.md).
export interface TrackRecordSignal {
  /** #697: set on Brain signals only; null for version 1. */
  recommendation?: IdeaRecommendation | null
  signal_id: number
  symbol: string
  name: string | null
  cap_tier: 'large' | 'midcap' | 'smallcap'
  strategy_name: string
  mode: 'paper' | 'real'
  generated_at: string
  age_days: number
  price: number
  stop_loss: number
  take_profit: number
  current_price: number | null
  confidence: number | null
  // The model's own score (0-1) from the signal's features; a version 1 EXIT stores `confidence` as 1 - score.
  // Absent on an older backend; null for a brain signal or an older row.
  model_score?: number | null
  outcome: 'TARGET_HIT' | 'STOP_LOSS_HIT' | 'EXPIRED_NO_HIT' | null
  outcome_pct: number | null
  outcome_at: string | null
  was_executed: boolean
  reason: string | null
  trade_net_pnl: number | null
  trade_return_pct: number | null
  // A brain idea from the blind trial: outcome, outcome_pct, outcome_at and current_price are null
  // until the trial's evaluation. Absent on an older backend.
  sealed?: boolean
}

/** Shadow Test: every ranked stock followed for 15 trading days, bought or not. Owner only, read only. */
export interface ShadowRunning {
  symbol: string
  rank: number
  group: string
  score: number
  word: string
  ranked_on: string
  paper_bought: boolean
  day: number
  today_pct: number | null
  since_pct: number | null
  position: number | null
  price_not_updated: boolean
}
export interface ShadowFinished {
  symbol: string
  rank: number
  group: string
  ranked_on: string
  ended_on: string | null
  outcome: 'target' | 'stop' | 'timeout'
  result_pct: number
  days: number | null
  paper_bought: boolean
}
export interface ShadowGroup {
  group: string
  finished: number
  target: number
  stop: number
  average_pct: number | null
}
export interface ShadowTestView {
  as_of: string
  label: string
  verdict: { state: 'too_early' | 'reviewable'; headline: string; detail: string; days_done: number; days_needed: number }
  totals: { running: number; finished: number; target: number; stop: number }
  groups: ShadowGroup[]
  running: ShadowRunning[]
  finished: ShadowFinished[]
  how: string[]
}

/** One block of the Company and news tab: where it came from, as of when, and whether it can be trusted. */
export interface CompanyBlock {
  state: 'ok' | 'out_of_date' | 'not_available'
  source: string
  as_of: string | null
  text?: string | null
  why?: string
}

export interface CompanyAnnouncementItem {
  at: string
  category: string
  summary: string
  attachment_url: string | null
}

/** What a company has filed, in plain words. Display only; never changes the brain's call. */
export interface CompanyView {
  symbol: string
  headline: string | null
  price_position: CompanyBlock
  ownership: CompanyBlock
  announcements: CompanyBlock & { items: CompanyAnnouncementItem[] }
  results: CompanyBlock
  coming_soon: string[]
  note: string
}

/** V2-M06-T06: owner-only company research placeholders. Made-up company and facts; nothing here is live. */
export interface CompanyResearchSample {
  sample: true
  company: string
  as_of: string
  notice: string
  sections: {
    id: string
    title: string
    state: 'ok' | 'out_of_date' | 'not_recorded'
    facts: {
      id: string
      text: string
      source_name: string
      published_at: string
      collected_at: string
      permission: string
    }[]
    note: string | null
  }[]
}

/** One stock in Stock Compare: its price change per period, from stored daily candles. Display only. */
export interface CompareStock {
  symbol: string
  name: string | null
  /** ok = has history; no_history = known stock with no stored candles; unknown = not a stock we know. */
  state: 'ok' | 'no_history' | 'unknown'
  as_of: string | null
  last_close: number | null
  /** Percent change per period label; null = not enough history for that period. */
  returns: Record<string, number | null>
}

export interface CompareView {
  periods: string[]
  stocks: CompareStock[]
}

/** Stored market candle used for short-term price-performance summaries. */
/** A current price with its own timestamp; independent of any stored brain decision. */
export interface PriceSnapshot {
  symbol: string
  state: 'live' | 'delayed' | 'stale' | 'close_only' | 'closed' | 'holiday' | 'no_data'
  price: number | null
  price_ts: string | null
  price_date: string | null
  prev_close: number | null
  prev_close_date: string | null
  change_pct: number | null
  age_seconds: number | null
  prev_close_mismatch: boolean
  note: string
}

export interface Candle {
  ts: string
  open: number
  high: number
  low: number
  close: number
  volume: number | null
}

export interface StrategySignal {
  /** #697: set on Brain signals only; null for version 1. */
  recommendation?: IdeaRecommendation | null
  id: number
  strategy_id: number
  instrument_id: number
  tradingsymbol: string
  name: string
  signal_type: SignalType
  mode: TradingMode
  price: number
  confidence: number | null
  suggested_quantity: number | null
  stop_loss: number | null
  take_profit: number | null
  reason: string | null
  // The model's actual technical readout at scoring time — see ml_swing.py's
  // evaluate(). Shape is stable in practice (every ml_swing signal carries
  // the same keys) but not schema-enforced, hence the loose typing.
  features: {
    probability?: number
    atr_14?: number
    avg_volume_20?: number
    daily_volatility_20?: number
    model?: string
    threshold?: number
    bear_market?: boolean
    return_5d?: number
  } | null
  was_executed: boolean
  rejection_reason: string | null
  advisory_only: boolean
  generated_at: string
}

export interface Trade {
  id: number
  symbol: string
  mode: TradingMode
  quantity: number
  entry_price: number
  exit_price: number
  entry_at: string
  exit_at: string
  holding_days: number
  gross_pnl: number
  charges: number
  net_pnl: number
  return_pct: number
  exit_reason: string | null
  exit_reason_label: string | null
  /** "PAPER SELL executed" or "Partial SELL completed", and which book it came from (Bot or Testing). */
  sell_label?: string
  book_label?: string
  is_win: boolean
  stop_loss: number | null
  take_profit: number | null
  entry_confidence: number | null
  last_confidence: number | null
  strategy_name: string | null
  cap_tier: string | null
  // How the stock moved after we sold it — null until enough trading days
  // have passed since exit_at for that checkpoint to exist yet.
  price_5d_after_exit: number | null
  return_5d_after_exit: number | null
  price_15d_after_exit: number | null
  return_15d_after_exit: number | null
}

export interface EquityPoint {
  date: string
  total_value: number
  cash: number
  holdings_value: number
  day_pnl: number
  drawdown_pct: number
  open_positions: number
  /** True for points from before the clean trial (28 Sep 2026). */
  before_trial?: boolean
}

export interface Strategy {
  id: number
  name: string
  description: string | null
  strategy_type: string
  params: Record<string, unknown>
  symbols: string[]
  is_active: boolean
  mode: TradingMode
  max_positions: number | null
  capital_allocation: number | null
  stop_loss_pct: number | null
  /** The stop the strategy really applies (ml_swing: the settled -4% from settings); null when it is set
   * per decision. Display only (#476). */
  effective_stop_loss_pct: number | null
  take_profit_pct: number | null
  max_daily_buys: number | null
  execution_mode: 'auto' | 'advisory'
  allow_pyramiding: boolean
  created_at: string
}

export interface StrategyType {
  strategy_type: string
  display_name: string
  description: string
  default_params: Record<string, unknown>
}

export interface StrategyPerformanceWindow {
  trades: number
  win_rate: number
  profit_factor: number
  net_pnl: number
}

export interface StrategyPerformance {
  id: number
  name: string
  strategy_type: string
  execution_mode: 'auto' | 'advisory'
  cap_tier: 'large' | 'midcap' | 'smallcap'
  is_active: boolean
  universe_size: number
  open_positions: number
  windows: {
    last_30d: StrategyPerformanceWindow
    last_90d: StrategyPerformanceWindow
    all_time: StrategyPerformanceWindow
  }
}

export interface StrategyPerformanceResponse {
  strategies: StrategyPerformance[]
  recommended_strategy_id: number | null
  recommendation_reason: string
}

export interface MLModel {
  id: number
  name: string
  version: string
  algorithm: string
  status: string
  n_samples: number | null
  prediction_horizon_days: number
  target_return_pct: number
  accuracy: number | null
  precision: number | null
  recall: number | null
  f1_score: number | null
  roc_auc: number | null
  training_symbols: string[]
  train_start: string | null
  train_end: string | null
  trained_at: string | null
  activated_at: string | null
  label_kind?: string
  stop_return_pct?: number | null
  metrics?: { walk_forward?: WalkForwardFold[] } & Record<string, unknown>
}

/** Body of POST /ml/approvals for a model (#328). Evidence is a repo file with its sha256, or a PR number. */
export interface ModelApprovalBody {
  kind: 'promote' | 'rollback'
  target: string
  reason: string
  protocol_verdict: string
  artifact_sha256: string
  evidence: Array<{ path: string; sha256: string } | { pr: number }>
}

/** One successive train/test window from ml/train.py::walk_forward. The
 * headline number is precision at the confidence threshold: of the calls the
 * model was confident enough to act on, how many worked out. */
export interface WalkForwardFold {
  fold: number
  skipped: boolean
  reason?: string
  n_train: number
  n_test: number
  train_start: string
  train_end: string
  test_start: string
  test_end: string
  metrics: {
    roc_auc?: number
    accuracy?: number
    threshold?: number
    precision_at_threshold?: number
    confident_signal_count?: number
  }
}

export interface Instrument {
  id: number
  instrument_token: number
  tradingsymbol: string
  name: string | null
  exchange: string
  instrument_type: string | null
  lot_size: number
  tick_size: number
  is_watchlisted: boolean
  is_active: boolean
}

/** What is true about a favourite right now (server: services/favourite_state.py). The page shows `text` as given. */
export type FavouriteStateName =
  | 'not_a_share'
  | 'waiting_for_data'
  | 'insufficient_history'
  | 'stale_data'
  | 'unsupported_model'
  | 'could_not_score'
  | 'waiting_for_scan'
  | 'analyzed'

export interface FavouriteState {
  state: FavouriteStateName
  /** Plain-English sentence, ready to show. */
  text: string
  /** Session date of the score (YYYY-MM-DD); only when analyzed. */
  as_of: string | null
  /** The model's own number from 0 to 1; only when analyzed. Not a trade signal. */
  score: number | null
  model: string | null
  horizon_days: number | null
  bars: number
  bars_needed: number
  last_bar: string | null
  /** True until the stock has a settled identity: shown as a small note, never blocks the state. */
  identity_pending: boolean
}

/** A saved stock whose symbol changed afterwards: the same stock under a new symbol (server: symbol history). */
export interface WatchlistRenamed {
  old_symbol: string
  new_symbol: string
  changed_on: string
}

/** How a saved idea turned out (GET /me/watchlist/outcomes): what was RECORDED by the tracker's plan rule. */
export type SavedIdeaOutcomeKind = 'target_hit' | 'stop_hit' | 'time_expired' | 'incomplete' | 'pending'

export interface SavedIdeaEvidence {
  found: boolean
  reason: string | null
  brain: {
    decision_id: number
    run_id: string
    published_at: string | null
    word: string
    score: number | null
    plan: { entry_low: number | null; entry_high: number | null; target: number | null; stop: number | null; horizon_days: number | null }
    reasons: string[]
    research_experiment: boolean
  } | null
  signal: {
    signal_id: number
    published_at: string | null
    type: string
    score: number | null
    plan: { price: number | null; target: number | null; stop: number | null; horizon_days: number | null }
  } | null
}

export interface SavedIdeaOutcome {
  symbol: string
  security_id: number | null
  name: string | null
  saved_on: string
  removed_on: string | null
  source: string
  outcome: SavedIdeaOutcomeKind
  label: string
  resolved_on: string | null
  day_number: number | null
  return_pct: number | null
  entry_price: number | null
  entry_source: string | null
  missing_days: number | null
  detail: string | null
  evidence_at_save: SavedIdeaEvidence
}

export interface SavedIdeaOutcomes {
  as_of: string
  grading_rule: { stop_pct: number; target_pct: number; horizon_days: number; source: string }
  counts: Record<SavedIdeaOutcomeKind, number>
  items: SavedIdeaOutcome[]
  note: string
}

/** One stock on a person's own watchlist (GET /me/watchlist). Not the bot's global watchlist. */
export interface MyWatchlistItem {
  symbol: string
  name: string | null
  added_at: string
  /** Set when the person took it off the list (shown under "Removed"). */
  removed_at: string | null
  note: string | null
  buy_price?: number | null
  quantity?: number | null
  /** Only for stocks on the list now. Older servers, or a failed read, omit it or send null. */
  favourite?: FavouriteState | null
  /** Set when the stock's symbol changed after it was saved. Absent on an older server. */
  renamed?: WatchlistRenamed | null
}

export interface MyWatchlist {
  items: MyWatchlistItem[]
  /** Most stocks one list may hold at a time. */
  limit: number
}

/** Where the entry price of a tracked stock came from. */
export type TrackerEntrySource = 'your_price' | 'added_close'
/** Status the server gives each tracked stock; the page never recomputes it. */
export type TrackerState = 'stop' | 'target' | 'time' | 'weak' | 'ok'

/** One stock in the Groww Tracker (GET /me/watchlist/tracker). Every number can be null. */
/** What to do with one holding today (#630). Display only: the owner acts in Groww. */
export interface TrackerAction {
  kind: 'sell_all' | 'sell_rest' | 'sell_half' | 'watch' | 'hold'
  shares: number
  reason: string
}

export interface WatchTrackerItem {
  symbol: string
  name: string | null
  added_at: string
  note: string | null
  buy_price: number | null
  /** IST calendar date the person bought it (YYYY-MM-DD). */
  bought_on: string
  /** Shares bought; null when not entered. */
  quantity: number | null
  /** Entry price x shares, in rupees; null without shares or an entry price. */
  invested: number | null
  /** (Now - entry) x shares, in rupees; null without shares or prices. */
  profit_amount: number | null
  entry_price: number | null
  entry_source: TrackerEntrySource | null
  last_price: number | null
  /** #685: the close last_price is (YYYY-MM-DD), and shares × that close. */
  price_date?: string | null
  current_value?: number | null
  /** Why there is no price, in plain words; null when there is one. */
  price_missing?: string | null
  return_pct: number | null
  today_pct: number | null
  days_done: number
  /** The day it is on; the day you added it is Day 1. Older servers omit it. */
  day_number?: number | null  // null when the buy date is unknown (#630)
  score_today: number | null
  score_prev: number | null
  score_delta: number | null
  score_first: number | null
  scores: { date: string; score: number }[]
  closes: { date: string; close: number }[]
  state: TrackerState
  /** Same block as on the list (GET /me/watchlist). Older servers omit it. */
  favourite?: FavouriteState | null
  /** Where the quantity and price come from. Older servers omit these four fields. */
  source?: 'manual' | 'groww'
  held_state?: 'unknown' | 'held' | 'not_held'
  groww_synced_at?: string | null
  /** True for a Groww row the app could not tie to one security (the internal id itself is never sent). */
  security_unresolved?: boolean
  security_unresolved_reason?: 'not_recognised' | 'conflict' | null
  /** Groww shows this many fewer shares than we have: the sale to confirm. */
  pending_sale_qty?: number | null
  /** The Brain's latest review of this holding (#388 phase 2). Groww account owner only; absent otherwise. */
  brain_review?: GrowwBrainReview | null
  /** False for a Groww stock first seen without a buy fill: buy date unknown, day-15 exit paused (#630). */
  buy_date_known?: boolean
  /** The app recommendation the buy followed: followed | own_pick | unknown (#630). */
  rec_state?: 'followed' | 'own_pick' | 'unknown' | null
  /** #697: true when everything this buy is linked to was a research experiment; then show `research_label`. */
  research_experiment?: boolean
  research_label?: string | null
  /** What to do today (#630): the plan's rules first, then the Brain. Null when not held. */
  action?: TrackerAction | null
}

/** The Brain's review of one Groww holding, made after a market close. Display only. */
export interface GrowwBrainReview {
  /** null: the Brain had no view of this stock (for example no recent prices); never a guessed word. */
  word: HoldingWord | null
  reasons: string[]
  /** The market session reviewed (YYYY-MM-DD, IST). */
  session_date: string
  market_mode: string | null
}

/** One sold stock in the Groww Tracker's "Sold records" (GET /me/watchlist/sold). */
export interface SoldRecord {
  symbol: string
  name: string | null
  bought_on: string
  sold_on: string
  /** Day 1 is the day it was bought. */
  days_held: number
  entry_price: number
  entry_source: TrackerEntrySource | null
  sell_price: number
  quantity: number | null
  invested: number | null
  return_pct: number | null
  profit_amount: number | null
  result: 'win' | 'loss' | 'flat' | null
}

export type GrowwSyncStatus = 'complete' | 'partial' | 'failed' | 'empty_unconfirmed'

/** Owner only. The server leaves it out for everyone else. */
export interface GrowwStatus {
  configured: boolean
  last_success_at: string | null
  last_status: GrowwSyncStatus | null
  last_attempt_at: string | null
  /** The sync to confirm when it came back empty. */
  last_sync_id?: number | null
  /** #685: what the last GOOD sync brought in (a failed sync after it keeps these). */
  holdings_count?: number | null
  fills_status?: 'ok' | 'failed' | null
  fills_count?: number | null
}

/** #685: one Groww holding next to the tracker. */
export type ReconcileStatus = 'match' | 'fills' | 'check' | 'unmatched'
export interface GrowwReconcileRow {
  isin: string
  groww_symbol: string | null
  symbol: string | null
  groww_qty: number
  groww_avg: number | null
  shown_qty: number
  app_qty: number | null
  app_avg: number | null
  pending_sale_qty: number | null
  status: ReconcileStatus
  note: string
}
export interface GrowwReconcile {
  synced_at: string | null
  rows: GrowwReconcileRow[]
  counts: Partial<Record<ReconcileStatus, number>>
}

/** #688: realized profit on Groww sales, with estimated charges. */
export type ReportLink = 'linked' | 'unlinked' | 'unresolved'
export interface GrowwReportCharges {
  brokerage: number
  stt: number
  exchange: number
  sebi: number
  stamp: number
  dp: number
  gst: number
  total: number
  kind: 'estimated'
  complete: boolean
  note: string | null
}
export interface GrowwReportTrade {
  /** #697: true when everything this buy is linked to was a research experiment; then show `research_label`. */
  research_experiment?: boolean
  research_label?: string | null
  key: string
  symbol: string
  isin: string | null
  source: 'groww_fill' | 'recorded_by_hand'
  link_state: ReportLink
  status: 'closed' | 'pending'
  pending_reason: string | null
  sold_on: string
  quantity: number
  sell_price: number
  gross: number | null
  net: number | null
  charges: GrowwReportCharges | null
  cost_method?: 'fifo' | 'average' | 'mixed'
  slices: { qty: number; cost: number; bought_on: string | null; method: 'fifo' | 'average'; gross: number }[]
  fills: { kind: 'buy' | 'sell'; trade_id: string | null; date: string; qty: number; price: number }[]
}
export interface GrowwReport {
  period: { key: string; start: string; end: string; date_basis: string }
  coverage: { state: 'empty' | 'partial' | 'full'; start: string | null; note: string; manual_sales_included: boolean }
  link_filter: string
  counts: Record<ReportLink, number>
  summary: {
    trades: number
    pending: number
    gross: number
    charges: number
    net: number
    charge_parts: Record<string, number>
    charges_kind: 'estimated'
    charges_complete: boolean
  }
  schedule: { source_url: string; checked_on: string; effective_from: string | null; kind: 'estimated'; unverified: string[] }
  trades: GrowwReportTrade[]
}

/** #685: held stocks valued at ONE close; rows on an older close or with no price are counted, not added. */
export interface TrackerTotals {
  price_date: string | null
  invested: number | null
  value: number | null
  pnl: number | null
  pnl_pct: number | null
  priced: number
  older_price: number
  no_price: number
}

export interface GrowwSyncResult {
  status: GrowwSyncStatus
  /** How many holdings Groww returned; null when the refresh failed before it had a count. */
  holdings_count: number | null
  /** When the refresh finished; null while it has not (the server may answer before it is stamped). */
  finished_at: string | null
}

export interface GrowwMatchItem {
  isin: string
  /** Groww's name for the holding, quantity and average price: any of them can be missing in a partial sync. */
  trading_symbol: string | null
  quantity: number | null
  average_price: number | null
  match_state: 'suggested' | 'needs_matching'
  suggested_symbol: string | null
  /** The stock the suggestion points at: what a one-tap "Use ..." posts. Null without a suggestion. */
  suggested_instrument_id: number | null
  /** Set when this holding was confirmed to a stock another Groww holding is also confirmed to: neither is
   *  followed until the owner picks the right stock for one of them. */
  conflict_symbol?: string | null
}

/** GET /groww/matching. Rows with no ISIN cannot be matched, so the server leaves them out of `items` and counts them. */
export interface GrowwMatching {
  items: GrowwMatchItem[]
  without_isin: number
}

export interface WatchTracker {
  as_of: string | null
  horizon_days: number
  items: WatchTrackerItem[]
  groww?: GrowwStatus
  totals?: TrackerTotals
}

export interface WatchlistHit {
  symbol: string
  name: string | null
}

export interface PredictionRun {
  symbol: string
  instrument_id: number
  probability: number
  predicted_class: number
  price: number
  ts: string
}

export interface HorizonAccuracy {
  horizon_days: number
  target_return: number
  total_predictions: number
  evaluable: number
  correct: number
  /** null when nothing is old enough to check ("no answer"), never 0 */
  accuracy: number | null
  avg_actual_return: number | null
}

export interface Prediction {
  id: number
  model_id: number
  instrument_id: number
  symbol: string
  ts: string
  predicted_class: number
  probability: number
  price_at_prediction: number
  actual_return: number | null
  was_correct: boolean | null
  evaluated_at: string | null
}

/** GET /ml/thresholds: the buy and exit levels the v1 bot really uses. */
export interface MlThresholds {
  buy_bar: number
  downtrend_boost: number
  downtrend_buy_bar: number
  exit_confidence: number
  watch_gap: number
  strong_gap: number
}

export interface MarketRegime {
  regime: 'bullish' | 'bearish' | 'unknown'
  volatility_level: 'elevated' | 'normal' | 'low' | 'unknown'
  nifty_close: number | null
  sma_50: number | null
  sma_200: number | null
  as_of: string | null
}

export interface ScanResult {
  strategies_run: number
  instruments_evaluated: number
  signals_generated: number
  buys: number
  exits: number
  executed: number
  errors: string[]
}

export interface MessageResponse {
  message: string
  detail: string | null
}

// --------------------------------------------------------------- finance --

export type FinanceDirection = 'DEBIT' | 'CREDIT' | 'UNKNOWN'
export type FinanceSourceType = 'phonepe_pdf' | 'icici_pdf' | 'csv'

/** The shared scope for Overview/Transactions/Net Worth — see Finance.tsx. */
export interface FinanceFilters {
  month?: string
  category?: string
  direction?: string
}

export interface FinanceTransaction {
  id: number
  txn_date: string
  month: string
  description: string
  amount: number
  direction: FinanceDirection
  status: string | null
  transaction_id: string | null
  source: string | null
  category: string
  is_manual_override: boolean
  is_reference_only: boolean
}

export interface FinanceIngestResult {
  file_name: string
  source_type: FinanceSourceType
  already_imported: boolean
  transactions_parsed: number
  transactions_imported: number
  duplicates_skipped: number
  message: string
}

export interface FinanceIngestedFile {
  id: number
  file_name: string
  source_type: FinanceSourceType
  status: string
  transaction_count: number
  message: string | null
  created_at: string
  deleted_at: string | null
}

export interface FinanceCalculationSummary {
  total_debits: number
  total_credits: number
  net: number
  transaction_count: number
}

export interface FinanceMonthlySummary {
  month: string
  total_expense: number
  transaction_count: number
  avg_transaction: number
}

export interface FinanceCategorySummary {
  category: string
  total_expense: number
  transaction_count: number
  avg_transaction: number
}

export interface FinanceMonthlyCategorySummary {
  month: string
  category: string
  total_expense: number
  transaction_count: number
}

export interface FinanceMerchantSummary {
  description: string
  total_expense: number
  transaction_count: number
}

export interface MutualFundSearchResult {
  scheme_id: number
  scheme_code: string
  name: string
  amc_name: string | null
  category: string | null
  is_tracked: boolean
}

export interface MutualFundHolding {
  id: number
  scheme_id: number
  scheme_name: string
  category: string | null
  units: number
  purchase_nav: number
  purchase_date: string
  latest_nav: number | null
  current_value: number | null
  cost_basis: number
  absolute_return: number | null
  absolute_return_pct: number | null
  annualized_return_pct: number | null
  volatility: number | null
  max_drawdown: number | null
}

export interface FinanceLoan {
  id: number
  account_number: string | null
  name: string
  principal: number
  annual_rate: number
  tenure_months: number
  emi: number
  extra_payment: number
  start_date: string
  outstanding: number
  scheduled_end: string
  estimated_close: string | null
  scheduled_pending_label: string
  pending_label: string
  monthly_interest: number
  yearly_interest: number
  total_interest: number
  estimated_interest: number
  interest_saved: number
  total_payable: number
}

// A monthly bill template, resolved against one month (default: the current
// one) — paid_this_month/amount_this_month/paid_at describe that month only,
// not the bill's whole history.
export interface FinanceRecurringBill {
  id: number
  name: string
  category: string | null
  default_amount: number
  is_active: boolean
  paid_this_month: boolean
  amount_this_month: number | null
  paid_at: string | null
}

export interface FinanceDailyCategory {
  id: number
  name: string
  is_active: boolean
}

export interface FinanceNetWorth {
  income_total: number
  expense_total: number
  cash_surplus: number
  investments_total: number
  liabilities: number
  mutual_funds_value: number
  net_worth: number
}

export interface FinanceCustomRule {
  id: number
  keyword: string
  category: string
  priority: number
}

export interface FinanceRuleUpsertResult {
  rule: FinanceCustomRule
  recategorized_count: number
}

export interface FinanceRecategorizeResult {
  recategorized_count: number
}

// ------------------------------------------------------------- risk layer --

export interface SectorExposure {
  sector: string
  value_inr: number
  pct_of_portfolio: number
}

export interface CurrentLimits {
  portfolio_value: number
  cash: number
  rung_value: number
  max_positions: number
  open_positions: number
  max_position_pct: number
  min_position_inr: number
  sector_rule: string
  sector_cap_pct: number | null
  max_adv_pct: number | null
  scale_out_enabled: boolean
  max_share_price_inr: number | null
  allowed_cap_tiers: string[]
  small_cap_budget_pct: number | null
  cash_floor_inr: number
  risk_per_trade_pct: number
  max_drawdown_pct: number
  regime: string
  plain_regime: string
  deployable_fraction: number
  deployable_ceiling_inr: number
  invested_inr: number
  room_inr: number
  sectors: SectorExposure[]
}

export interface SystemState {
  new_entries_enabled: boolean
  exits_enabled: boolean
  halt_reason: string | null
  halted_at: string | null
  halted_by: string | null
}

export interface RiskEvent {
  id: number
  ts: string
  mode: string
  strategy_id: number | null
  instrument_id: number | null
  symbol: string | null
  rule: string
  reason: string
  amount_inr: number | null
}

// ------------------------------------------------------------ calibration --

export interface CalibrationBucket {
  lower: number
  upper: number
  n: number
  wins: number
  observed_rate: number | null
  mean_confidence: number | null
  calibration_gap: number | null
  mean_outcome_pct: number | null
  worst_outcome_pct: number | null
  meaningful: boolean
}

export interface CalibrationReport {
  source: string
  mode: string | null
  strategy_id: number | null
  since: string | null
  model_id: number | null
  label_kind: string | null
  total_scored: number
  excluded_below_min: number
  brier_score: number | null
  buckets: CalibrationBucket[]
}

// ---- Real Zerodha buy & sell report --------------------------------------
export interface RealReportSummary {
  bought_value: number
  sold_value: number
  buy_count: number
  sell_count: number
  realized_pnl: number
  gross_pnl: number
  charges: number
  winning_sales: number
  losing_sales: number
  average_holding_days: number | null
  best_stock: { symbol: string; pnl: number } | null
  worst_stock: { symbol: string; pnl: number } | null
  open_pnl: number | null
  open_value: number | null
  open_invested: number | null
}

export interface RealReportStock {
  symbol: string
  bought_qty: number
  bought_value: number
  sold_qty: number
  sold_value: number
  realized_pnl: number
  open_qty: number
  open_avg_price: number | null
  last_price: number | null
  open_pnl: number | null
}

export interface RealReportSale {
  symbol: string
  quantity: number
  buy_date: string
  sell_date: string
  buy_price: number
  sell_price: number
  gross_pnl: number
  charges: number
  net_pnl: number
  pnl_pct: number
  holding_days: number
}

export interface RealReportFill {
  id: number
  symbol: string
  side: 'BUY' | 'SELL'
  quantity: number
  price: number
  value: number
  executed_at: string
  source: 'api' | 'csv'
}

export interface RealReport {
  summary: RealReportSummary
  by_stock: RealReportStock[]
  closed: RealReportSale[]
  unmatched_sales: { symbol: string; quantity: number; sell_date: string; sell_price: number }[]
  fills: RealReportFill[]
  records: { total_fills: number; first_at: string | null; last_at: string | null }
  holdings_note: string | null
}

// ---------------------------------------------------------------- brain --
// The TradeMind brain: it only records decisions; it never places orders.

export type IdeaWord = 'TRADE' | 'WATCH' | 'WAIT' | 'AVOID'
export type HoldingWord = 'HOLD' | 'MONITOR' | 'REDUCE' | 'EXIT'
export type MarketMode = 'NORMAL' | 'DEFENSIVE' | 'NO_NEW_TRADES'
export type ModuleMode = 'on' | 'shadow' | 'off'

/** What a score really meant on unseen days (display only; `confidence` stays the raw ranking). */
export interface BrainHonestScore {
  /** `unverified`: the model that produced the score, or the evidence's own model, could not be confirmed. */
  status: 'measured' | 'calibrated' | 'not_measured' | 'unverified' | 'no_score'
  honest_chance?: number
  rule?: string
  caveat?: string
  note?: string
  period?: { from: string; to: string }
  /** D2: set by the server beside evidence from past runs; print it as sent. Absent when none is quoted. */
  research_status?: string
  research_note?: string
  track_record?: {
    enough_evidence: boolean
    hit_rate?: number
    n?: number
    windows?: number
    lowest_window?: number | null
    highest_window?: number | null
    text?: string
  }
}

/** One check a Brain decision saved (#261), as sent for display (#386): no reason text or values. */
export interface DecisionCheck {
  check: string
  state: 'PASS' | 'BLOCK' | 'UNAVAILABLE' | 'SKIPPED'
  required: boolean
}

/** #697: the server's answer on whether an idea is a customer recommendation. Actionability comes only from `actionable`. */
export interface IdeaRecommendation {
  status: 'recommendation' | 'research_experiment' | 'not_applicable'
  actionable: boolean
  reasons: { code: string; text: string }[]
  experiment: string | null
  validated_model: { model_name: string; model_version: string; policy_code: string; evidence_path: string } | null
}

/** One reason an idea is not a TRADE (backend services/why_not_trade.py). `detail` is what the brain stored, or null. */
export type WhyNotItem = import('../trademind/whyNotTrade').WhyItem

export interface BrainDecision {
  id: number
  /** The buy level the brain stored in its own reason line (0-100); `value` is null when no stored line names one. Absent on an older server. */
  buy_level?: { value: number | null; source: 'stored_reason' | null } | null
  run_id: string
  symbol: string
  /** The stock's permanent id on the run's own day; null when the symbol was not recognised. Absent from an older server. */
  security_id?: number | null
  kind: 'idea' | 'holding'
  word: IdeaWord | HoldingWord
  reasons: string[]
  entry_low: number | null
  entry_high: number | null
  target: number | null
  stop: number | null
  /** Null for a non-owner caller when the idea is not an actionable recommendation (#697). */
  qty: number | null
  horizon_days: number
  /** #697: the horizon the score was trained for; null = unknown. Absent on an older backend. */
  prediction_horizon_days?: number | null
  /** #697: the plan's window. Absent on an older backend (use `horizon_days`). */
  plan_horizon_days?: number
  /** #697: whether this idea may be shown as a recommendation. Absent on an older backend = NOT actionable. */
  recommendation?: IdeaRecommendation
  confidence: number | null
  /** What `confidence` is: "model" or "combined" = a model score; empty (null) = another opinion's conviction, not
   *  a score. Absent on an older backend (the number is then shown as before). */
  score_source?: string | null
  honest_score?: BrainHonestScore | null
  /** Why there is no score (#618): set only when an idea/holding has none. Absent on an older backend. */
  no_score_reason?: { code: string; text: string; observed?: string } | null
  evidence_text: string | null
  /** #386: the checks this decision saved (#261); null when none were saved. */
  checks?: DecisionCheck[] | null
  downgraded_from: string | null
  downgrade_reason: string | null
  overruled_word: string | null
  overrule_reason: string | null
  overruled_by: string | null
  overruled_at: string | null
  /** Display-only (bx10): what would have to change for a TRADE; empty for TRADE and holdings. */
  what_would_change?: { key: string; text: string }[]
  /** #242: why this idea is not a TRADE, worked out once on the server. Absent on an older server. */
  why_not?: WhyNotItem[]
  /** The stock-level verdict public screens show. For the owner `word` is the test portfolio's decision; this is the stock's. */
  stock_verdict?: string
  /** Owner only: true when only the account's room held the idea back (`word` stays the canonical decision; screens explain the room separately). */
  stock_verdict_restored?: boolean
}

/** One market-context record for a run (GET /brain/runs/{id}/market): the stored mode and reason, and the key
 *  inputs as read for THAT run (point in time). An input the feeds could not give is null and named in `not_available`. */
export interface MarketContext {
  run_id: string
  as_of: string
  mode: MarketMode | null
  reason: string | null
  /** "Reconstructed from stored feeds for this run (not stored at decision time)": never the exact decision inputs. */
  label: string
  reconstructed: boolean
  run_at_ist: string
  missing: Record<string, boolean>
  feeds: { feed: string; source: string; latest_date: string | null; missing: boolean; inputs: string[] }[]
  inputs: {
    index_close: number | null
    trend: 'up' | 'down' | 'sideways' | null
    volatility: 'low' | 'normal' | 'elevated' | null
    breadth_pct: number | null
    fii_net_5d_cr: number | null
    vix: number | null
  }
  not_available: string[]
}

/** A daytime or "why" check made after the newest night, with a stricter market mode (services/stock_profile_context). */
export interface BrainDaytimeCheck {
  run_id: number | string
  run_at: string
  mode: 'DEFENSIVE' | 'NO_NEW_TRADES'
  reason: string | null
}

export interface BrainBanner {
  mode: MarketMode | null
  headline: string | null
}

export interface BrainQuality {
  overall: { score: number; fresh: boolean; issues: string[] } | null
  stale: string[]
}

/** queued → running → done | failed. `superseded` = an earlier run of the same
 *  day, replaced by a newer one (kept for history, left out of results). */
export type BrainRunStatus = 'queued' | 'running' | 'done' | 'failed' | 'superseded'

/** Steps finished so far while a queued run is thinking. */
export interface BrainRunProgress {
  done: number
  total: number | null
  step: string | null
}

export interface BrainRunSummary {
  run_id: string
  kind: 'nightly' | 'intraday' | 'why'
  as_of: string
  live: boolean
  started_at: string
  ms: number
  status: BrainRunStatus
  error: string | null
  progress?: BrainRunProgress | null
  banner: BrainBanner
  counts: Record<string, number>
}

/** POST /brain/runs only queues a run (the worker runs it). */
export interface BrainRunQueued {
  run_id: string
  status: BrainRunStatus
  kind: string
  book: string
  requested_at: string | null
  already_running: boolean
}

export interface BrainSector {
  sector: string
  name: string
  rank: number
  of_total: number
  strength_20d: number | null
  rotation: 'leading' | 'improving' | 'weakening' | 'lagging' | 'unknown'
}

export interface BrainSituation {
  scope: 'market' | 'sector' | 'stock'
  subject: string
  label: string
  confidence: number
  is_unknown: boolean
  suggest_defensive: boolean
  evidence: string[]
}

export interface BrainEpisode {
  label: string
  start_day: string
  end_day: string | null
  days: number | null
  nifty_change: number | null
}

export interface BrainPortfolioView {
  largest_position?: [string, number] | null
  top_sector?: [string, number] | null
  holdings_moving_together?: [string, string, number][]
}

export interface BrainWhatIf {
  symbol: string
  qty: number
  price: number
  value: number
  cash_after: number
  stock_share_after: number
  sector_name: string | null
  sector_share_after: number | null
  warnings: string[]
}

export interface BrainTrack {
  symbol: string
  opened_on: string | null
  plan_horizon?: { days: number | null; recorded: boolean }
  points: { day: string; day_n: number; ret: number; status: string; reason: string; stop: number | null }[]
  band: [number, number, number, number][]
}

export interface BrainRun extends BrainRunSummary {
  book: string
  /** Only on the newest nightly answer; null when no newer check was stricter. Absent on an older server. */
  stricter_daytime_check?: BrainDaytimeCheck | null
  requested_at?: string | null
  finished_at?: string | null
  modules: Record<string, ModuleMode>
  quality: BrainQuality
  sectors: BrainSector[]
  situations: BrainSituation[]
  portfolio: BrainPortfolioView
  decisions: BrainDecision[]
}

export interface BrainTraceEvent {
  step: string
  module_id: string
  status: 'used' | 'shadow' | 'fallback' | 'skipped' | 'rejected' | 'finished' // finished: failed run's steps (X5)
  reason: string
  ms: number
  version: string
}

export interface BrainModuleInfo {
  id: string
  name: string
  step: string
  kind: string
  version: string
  mode: ModuleMode
  mandatory: boolean
}

export interface BrainModules {
  steps: { step: string; modules: string[] }[]
  modules: BrainModuleInfo[]
}

export interface BrainWhy {
  run_id: string
  /** When this live answer was made (IST), and last night's stored word for the stock if it was in today's nightly (INT-06 E4). */
  answered_as_of?: string | null
  nightly?: { word: string; run_id: string } | null
  banner: BrainBanner
  decision: BrainDecision | null
  trace: BrainTraceEvent[]
  /** Only on a past-day answer (?on=): the IST day it was stored for, and why there is no decision when there is none. */
  stored_for?: string
  note?: string
}

export interface BrainHealth {
  last_run: {
    run_id: string
    kind: string
    started_at: string
    status: string
    ms: number
    error: string | null
  } | null
  last_nightly_ok: string | null
  failed_runs_7d: number
  data: { score: number | null; fresh: boolean | null; issues: string[] }
  stale_count: number
}

export interface BrainAlertPreview {
  items: { key: string; kind: string; symbol: string | null; text: string }[]
  text: string | null
}

/** One alert the brain really sent (a brain_alerts row), for the top-bar bell. */
export interface BrainAlertRecord {
  id: number
  kind: string
  text: string
  alert_date: string
  sent_at: string
  channel: string
}

export interface BrainAlertSend {
  sent: boolean
  count: number
  text: string | null
}

// -------------------------------------------------------- brain: learning --
// M09 learning loop: a read-only report on how the brain's past ideas
// actually worked out, plus proposals it wants the owner's permission to
// act on (constitution C9 — nothing changes until Accept is pressed).

export interface BrainLearningBand {
  band: string
  n: number
  /** Average confidence the brain carried in this band, 0..1. */
  said: number
  /** Share that actually hit target, 0..1. */
  hit: number
  /** Average outcome in R (return ÷ the 4% risked). */
  avg_r: number
}

export interface BrainLearningWord {
  word: string
  n: number
  hit: number
  avg_r: number
}

export interface BrainLearningWeek {
  week: string
  n: number
  hit: number
  avg_r: number
}

export interface BrainDrift {
  feature: string
  psi: number
  level: 'stable' | 'moderate' | 'major'
}

export interface BrainLearning {
  since: string | null
  n_scored: number
  by_band: BrainLearningBand[]
  by_word: BrainLearningWord[]
  by_week: BrainLearningWeek[]
  failures: string[]
  drift: BrainDrift[]
  drift_lines: string[]
  drift_note: string | null
  note: string | null
  // The blind trial: the breakdowns cover only ideas decided before `sealed_from`; the rest are counted.
  sealed?: boolean
  sealed_from?: string
  sealed_text?: string
  n_scored_before_trial?: number
  n_scored_sealed?: number
}

export type BrainProposalStatus = 'open' | 'accepted' | 'dismissed'

export interface BrainProposal {
  id: number
  kind: string
  title: string
  evidence: string
  // True when the proposal was made during the blind trial: `evidence` is then the sealed sentence.
  evidence_sealed?: boolean
  // True when the whole proposal is sealed (blind trial): `title` and `evidence` are sealed sentences and
  // `change` is empty. It cannot be judged blind, so the pages show it without Accept / Reject.
  sealed?: boolean
  sealed_note?: string
  change: Record<string, unknown>
  status: BrainProposalStatus
  created_at: string
  decided_by: string | null
  decided_at: string | null
  decided_note: string | null
}

// M18 go-live: the brain beside version 1, scored the same way.
export interface BrainCompareSummary {
  // The rule these ideas were scored on, in plain words (top-level brain / version1 only).
  scored_on?: string
  ideas: number
  finished: number
  hit_rate: number | null
  stopped: number | null
  avg_outcome_pct: number | null
  // Brain ideas from the blind trial: counts only, every result null.
  sealed?: boolean
}

export interface BrainCompareStrategy extends BrainCompareSummary {
  name: string
  is_brain: boolean
}

export interface BrainCompareWeek {
  week: string
  brain: BrainCompareSummary
  version1: BrainCompareSummary
}

export interface BrainCompare {
  days: number
  first_day: string | null
  last_day: string | null
  strategies: BrainCompareStrategy[]
  brain: BrainCompareSummary
  version1: BrainCompareSummary
  by_week: BrainCompareWeek[]
  scored_on_warning?: string
  note: string
  brain_finished: number
  needed: number
  // The blind trial: brain results are sealed from `sealed_from`; `brain_before_trial` has the days before.
  sealed?: boolean
  sealed_from?: string
  sealed_text?: string
  brain_before_trial?: BrainCompareSummary & { to: string }
}

export type BrainStageName = 'shadow' | 'approval' | 'auto'

export interface BrainStageChange {
  stage: BrainStageName
  previous_stage: BrainStageName
  changed_by: string
  reason: string
  changed_at: string
}

export interface BrainStage {
  stage: BrainStageName
  plain: string
  finished: number
  // Finished practice ideas that version 1's safety limits would have stopped.
  // Scored, but not counted in `finished`. Absent on an older backend.
  finished_blocked?: number
  needed: number
  // Unsealed: true only when `finished` reaches `needed` AND the forward trial's pass rule passes.
  // Sealed (the blind trial): true when the counts are met; the server still checks the pass rule.
  ready: boolean
  sealed?: boolean
  // The forward trial's rule ("too early", "pass", "behind", "error"; while sealed only "too early",
  // "sealed" or "error", with counts and no profit / beats-random flags) and its plain sentence.
  trial?: {
    word: string; sessions?: number; finished?: number; profit?: boolean; beats_random?: boolean
    counts_met?: boolean; sealed?: boolean; text?: string
  }
  trial_plain?: string | null
  history: BrainStageChange[]
}

export type BrainApprovalStatus = 'pending' | 'waiting' | 'approved' | 'rejected' | 'expired'

export interface BrainApproval {
  id: number
  symbol: string
  decision_day: string
  price: number
  stop_loss: number | null
  take_profit: number | null
  suggested_qty: number | null
  reason: string
  status: BrainApprovalStatus
  status_plain: string
  decided_by: string | null
  decided_at: string | null
  decided_note: string | null
  position_id: number | null
  result_note: string | null
  created_at: string | null
  valid_until: string | null
  /** #697: whether the idea behind this approval may be bought. Absent = NOT actionable. */
  recommendation?: IdeaRecommendation | null
}

/** The trading numbers, the trial's session count and the holiday list (GET /config/trading-rules). Fractions: 0.08 is +8%. */
export interface TradingRulesDto {
  research: {
    version: string
    sha256: string
    horizons: {
      horizon: number
      target_pct: number
      stop_pct: number
      half_out_pct: number | null
      max_sessions: number
      research_only: boolean
    }[]
  }
  brain_plan: { target_pct: number; stop_pct: number; half_out_pct: number; max_sessions: number }
  /** #697: models with signed evidence for a horizon and policy. Empty today. Absent on an older backend. */
  validated_models?: {
    model_name: string
    model_version: string
    model_id: number | null
    horizon_days: number
    label_kind: string
    target_pct: number
    stop_pct: number
    policy_code: string
    evidence_path: string
    evidence_sha256: string
    approved_on: string
  }[]
  /** #697: per window ("5", "10", "15"): has a model been validated for it. Absent on an older backend. */
  horizon_validation?: Record<string, 'validated' | 'not_validated'>
  /** Read-only risk limits shown to people; the server enforces them, nothing here changes them. */
  risk_limits: { max_drawdown_pct: number }
  trial: { start: string; min_sessions: number; sessions_so_far: number }
  calendar: { holidays: string[] }
}

/** The app's one market clock (GET /market/session). */
export interface MarketSession {
  state: 'pre_open' | 'open' | 'closed' | 'weekend' | 'holiday'
  plain: string
  trading_day: boolean
  opens_at: string | null
  closes_at: string | null
  next_open: string
  next_close: string
  last_closed_trading_day: string
  /** Today's date in India (IST), YYYY-MM-DD. Optional: an older server does not send it. */
  today?: string
  /** The last 20 finished trading days, newest first (starts at last_closed_trading_day). */
  recent_closed_trading_days?: string[]
  /** Newest daily price date (IST), YYYY-MM-DD, null when there are no prices. Optional: older servers. */
  latest_candle_date?: string | null
  calendar_warning: string | null
  /** The server's one freshness answer (core/bar_freshness.py). Optional: older servers do not send it. */
  bar_freshness?: BarFreshness
}

/** Are the daily prices up to date? Expected bar = newest session that has closed; latest = newest bar on file.
 * A missing bar is "awaiting" until the next session's open, then "stale". No provider publication time is assumed. */
export interface BarFreshness {
  status: 'current' | 'awaiting' | 'stale' | 'missing' | 'incomplete'
  expected_session: string
  latest_available: string | null
  due_session: string
  sessions_behind: number | null
  reason: string
}

export interface RealOrdersStatus {
  enabled: boolean
  max_order_inr: number
  max_day_inr: number
  spent_today_inr: number
  market_open: boolean
  market_text: string
  waiting: { symbol: string; side: 'BUY' | 'SELL'; quantity: number; placed_at: string | null }[]
}

export interface RealAccount {
  cash_available: number
  invested: number
  current_value: number
  total_pnl: number
  total_pnl_pct: number | null
  day_pnl: number
  account_value: number
  stocks: number
}

export interface RealOrder {
  order_id: number
  symbol: string
  side: 'BUY' | 'SELL'
  quantity: number
  status: string
  message: string | null
}

// ---- Brain Observatory (Phase 1A, read-only) ----
export type ObsFlags = Record<
  | 'expected' | 'executed' | 'valid_output' | 'used' | 'shadow' | 'switched_off' | 'failed' | 'not_observed'
  | 'not_applicable' | 'not_installed_then' | 'unknown' | 'unknown_module' | 'duplicate' | 'conflicting',
  boolean
>
export interface ObsModuleRow {
  module_id: string
  step: string | null
  step_source: string | null
  mode_recorded: string | null
  statuses: string[]
  flags: ObsFlags
  inferred: Record<string, boolean>
  corroboration: 'corroborated' | 'single_source' | 'no_record' | 'conflicting' | 'not_installed'
  conflicts: string[]
  failure_messages: string[]
}
export interface ObsRunSummary {
  id: string; kind: string; live: boolean; status: string; book: string; as_of: string; day: string
  started_at: string | null; finished_at: string | null; ms: number; error: string | null
}
export interface ObsNightly { state: string; run_id?: string; run_ids?: string[]; expectation: string }
export interface ObsRunsCursor { after_started_at: string; after_id: string }
export interface ObsRuns {
  date: string; nightly: ObsNightly; intraday: Record<string, number | boolean>; items: ObsRunSummary[]
  next_cursor: ObsRunsCursor | null; redacted_fields: string[]
}
export interface ObsRunDetail {
  run: ObsRunSummary; headline: string; banner: { mode: string | null; headline: string | null }
  modules: ObsModuleRow[]; counts: Record<string, number | Record<string, number> | string[]>
  step_fallbacks: { step: string; reason: string }[]
  outside_steps: { module_id: string; state: string; detail: string }[]
  stage_that_day: { stage: string | null; label: string }
  words: { idea: Record<string, number>; holding: Record<string, number>; ideas_total: number; holdings_total: number }
  universe_relation: { state: string; universe?: number; ideas: number; holdings: number; allowed?: number[]; why?: string }
  recording: { card: string; phase: string; not_recorded: string[]; versions: string }
  check_counts: Record<string, Record<'PASS' | 'BLOCK' | 'UNAVAILABLE' | 'SKIPPED', number>> | null
  redacted_fields: string[]
}
export interface ObsEvidenceCheck { check: string; required: boolean; state: string; reason: string | null }
export type ObsEvidence =
  | { state: 'not_recorded' }
  | {
      state: 'recorded'; checks: ObsEvidenceCheck[]; primary_reason_code: string | null
      prediction_id: string | null; model_name: string | null; model_version: string | null
      prediction_horizon_days: number | null; input_cutoff: string | null
    }
export interface ObsStockBrief { id: number; symbol: string; kind: string; word: string; confidence: number | null; score_source: string | null }
export interface ObsStocks { items: ObsStockBrief[]; next_cursor: { after_id: number } | null }
export interface ObsStockDetail {
  decision: ObsStockBrief & {
    entry_low: number | null; entry_high: number | null; target: number | null; stop: number | null; qty: number
    horizon_days: number; reasons: string[]; evidence_text: string | null; downgraded_from: string | null
    downgrade_reason: string | null; downgrade_label: string
    overrule: { word: string; overrule_reason: string | null; at: string | null; by: string } | null
    outcome: {
      outcome: string | null; gross_return: number | null; days: number | null; resolved_on: string | null
      source: string; sealed?: boolean
    } | null
  }
  features: { state: string; why?: string; close?: number; atr_14?: number | null; bar_date?: string }
  evidence: ObsEvidence
  stale: { listed_stale?: boolean; note?: string; state?: string }
  tracker: { book?: string; label: string; rows: { day: string; day_n: number; ret: number; status: string; reason: string }[] }
  instrument: { label: string; current: { exchange: string; instrument_token: number }[] }
  influence: { state: string; text: string }
  not_recorded: Record<string, string>
  redacted_fields: string[]
}
export interface ObsClaim {
  claim: string; label: string; word: string; numeric: string | null; independence: string | null
  independence_note: string; protocol_id: string | null; tested_subject: string | null
  numbers: Record<string, number | string> | null; problems: string[]
}
export interface ObsGradeGroup { available: boolean; why?: string; count: number; avg_gross_return: number | null; by_outcome: Record<string, number> }
export interface ObsEdge { available: boolean; why?: string; source: string; days?: number; mean?: number | null; lower_bound?: number | null; word?: string }
export interface ObsFigure {
  available: boolean; why?: string; source: string
  picked?: number; finished?: number; open?: number; no_data?: number
  avg_net?: number | null; hit_rate?: number | null
  draws?: number; avg_net_mean?: number | null; p5?: number | null; p95?: number | null; beaten_share?: number | null
}
export interface ObsOutcomes {
  category: 'practice' | 'backtest' | 'paper'
  stored_grades: {
    available: boolean; why?: string; count: number; avg_gross_return: number | null; source: string
    all_words_note?: string; by_word?: Record<string, ObsGradeGroup>; trade?: ObsGradeGroup
  }
  computed: {
    candidate: ObsFigure; every_stock: ObsFigure; random_5: ObsFigure; momentum_5: ObsFigure
    nifty_matched: ObsFigure; cash: ObsFigure; edge?: ObsEdge; costs: string; defs?: string; label?: string
  }
  excluded?: { other_stage_days: number | null; other_book_runs: number }
  label: string
  // The blind trial: figures above cover only `results_period` (null = none); `sealed` counts the trial days.
  results_period?: { from: string; to: string } | null
  sealed?: {
    from: string; to: string; text: string; sessions: number; trade_ideas: number; graded: number; graded_trade: number
  }
}
export interface ObsByKey { [key: string]: number }
export interface ObsDay {
  day: string; nightly: ObsNightly
  counts: { idea: ObsByKey; holding: ObsByKey; ideas_total: number; holdings_total: number } | null
  universe: number | null
  intraday: Record<string, number | boolean>
  tracked: { by_book: ObsByKey; label: string }
  signals: { by_mode: ObsByKey; label: string }
  paper_orders: { by_mode: ObsByKey; label: string }
  other_runs: { id: string; kind: string; live: boolean; status: string }[]
}
export interface ObsDays { days: ObsDay[]; redacted_fields: string[] }
export interface ObsLearning {
  results_collected: number; results_collected_label: string; changes_proposed: ObsByKey; learning_checks: number
  proven_improvement: ObsClaim; note: string; redacted_fields: string[]
}
export interface ObsScoreBand {
  band: string; ideas: number; finished?: number; hit_rate: number | null
}
export interface ObsScoreBands {
  question: string; rule: string; trial_start: string
  /** research_note: D2 past-test sentence from the server, for this table only (never `live`). */
  development: { source: string; period: string; note: string; bands: ObsScoreBand[]; research_status?: string; research_note?: string }
  live: { period: 'before_trial' | 'trial'; from: string; to: string; label: string; sealed: boolean; bands: ObsScoreBand[] }[]
}

export interface ObsForwardGate {
  word: string; why: string; cohort_from: string; cohort_to: string; cohort: string
  gate?: { sessions: number; finished: number; word: string; counts_met?: boolean }
  sealed?: boolean
}

// ------------------------------------------------------------------ horizon experiments (research ledger) --

export interface ExperimentHorizonReport {
  horizon: number
  label: string
  verdict: string
  closed: number
  open: number
  pending: number
  data_issues: number
  void: number
  independent_samples: number
  independent_entry_dates: number
  non_overlapping: number
  minimum_needed: number
  period: { from: string | null; to: string | null }
  mean_net_return: number | null
  median_net_return: number | null
  mean_net_return_per_day: number | null
  mean_excess_vs_nifty: number | null
  mean_excess_vs_universe: number | null
  net_return_range_90: [number, number] | null
  win_rate: number | null
}

export interface ExperimentReport {
  protocol: Record<string, unknown> & { code: string; cutoff_ist?: string; min_independent_samples?: number }
  owner_selected_note: string
  intended_filter: number | null
  horizons: ExperimentHorizonReport[]
  rejected_picks: number
  limits: string[]
}

export interface ExperimentOutcome {
  selection_id: number
  symbol: string
  intended_horizon: number | null
  horizon: number
  state: 'pending' | 'open' | 'closed' | 'data_issue' | 'void'
  entry_session: string | null
  exit_session: string | null
  mark_session: string | null
  entry_price: number | null
  exit_price: number | null
  gross_return: number | null
  net_return: number | null
  costs_inr: number | null
  slippage_inr: number | null
  nifty_return: number | null
  universe_return: number | null
  universe_count: number | null
  buy_hold_return: number | null
  excess_vs_nifty: number | null
  excess_vs_universe: number | null
  data_flags: Record<string, unknown>
  scored_at: string
}

export interface ExperimentSelection {
  id: number
  symbol: string
  intended_horizon: number | null
  note: string | null
  submitted_at: string
  submitted_by: string
  entry_session: string | null
  status: 'accepted' | 'rejected'
  reject_reason: string | null
  supersedes_id: number | null
}

export interface ExperimentPickIn {
  symbol: string
  intended_horizon: number | null
  note?: string | null
}


// ---- Model registry (phase 1, owner only) --------------------------------

export interface RegistryEvidenceItem {
  label: string
  value: number | null
  note?: string
}

export interface RegistryRange {
  min: number
  median: number
  max: number
}

export interface RegistryPrecision {
  /** Share of the model's confident calls that were right in the test period; null when there were none. */
  precision: number | null
  n_signals: number | null
  /** 95% range from the counts; null when the counts are missing or zero. */
  interval_95: { low: number; high: number } | null
}

/** V2-M03-T02 slice 2: whether a stored AUC or precision was measured, is a trainer's fill-in (the value is then
 * null) or cannot be told apart (the stored number is kept and labelled). Null when there is no value to judge. */
export type RegistryCheck = { status: 'measured' | 'placeholder' | 'ambiguous'; reason: string | null } | null

/** The model's own stored history test (V2-M03-T02). Read-only; every value is null when not stored. */
export interface RegistryEvaluation {
  n_test: number | null
  n_train: number | null
  test_start: string | null
  test_end: string | null
  embargo_days: number | null
  asof_cutoff: string | null
  threshold: number | null
  at_threshold: RegistryPrecision
  held_out: {
    accuracy: number | null
    precision: number | null
    recall: number | null
    f1: number | null
    roc_auc: number | null
  }
  /** Optional: an older server sends none, and the values then show as before. */
  checks?: { held_out_roc_auc: RegistryCheck; held_out_precision: RegistryCheck; at_threshold_precision: RegistryCheck }
  walk_forward: {
    n_folds: number
    n_scored: number
    folds: (RegistryPrecision & {
      fold: number | null
      scored: boolean
      skipped_reason: string | null
      test_start: string | null
      test_end: string | null
      n_test: number | null
      roc_auc: number | null
      checks?: { roc_auc: RegistryCheck; precision: RegistryCheck }
    })[]
    spread: { n_test: RegistryRange | null; roc_auc: RegistryRange | null; precision: RegistryRange | null }
  }
}

/** One model input with its plain-English line (backend glossary). */
export interface InputDescription {
  name: string
  /** "No description yet" when the glossary has no line for this input. */
  description: string
  described: boolean
}

/** One share of the live record: k of n, the share (null when n is 0) and the 95% range (null below the day minimum). */
export interface LiveShare {
  n: number
  k: number
  share: number | null
  range: { low: number; high: number } | null
}

export interface LiveRecordGroup {
  label_kind: string
  graded: number
  days: number
  matched: LiveShare
  yes_calls: LiveShare & { days: number }
  range_shown: boolean
  waiting: number
  ended_not_graded: number
}

/** The bot's own graded calls for one model (V2-M03-T02). Null when it has made none. */
export interface RegistryLiveRecord {
  min_days: number
  groups: LiveRecordGroup[]
}

export interface RegistryModel {
  slot: string | null
  /** From services/model_registry.role_of: a stored role is "recorded"; a fold-style name alone is not. */
  role: { role: HorizonModelRole; recorded: boolean }
  provenance: {
    model_id: number
    name: string
    version: string
    algorithm: string
    horizon_days: number
    target_return_pct: number | null
    stop_return_pct: number | null
    label_kind: string | null
    n_inputs: number | null
    inputs_fingerprint: string | null
    n_training_symbols: number | null
    training_universe_fingerprint: string | null
    n_samples: number | null
    train_start: string | null
    train_end: string | null
    trained_at: string | null
    calibration: string
    model_file_fingerprint: string
    /** The model card stored in the registry row (metrics.card); null when the row holds none. Read-only. */
    card: {
      git_sha: string | null
      git_dirty: boolean | null
      feature_code_sha256: string | null
      /** Package name to version; null means the package was not installed when the model was trained. */
      libraries: Record<string, string | null> | null
      seed: number | null
    } | null
    /** Where the card came from: its registry record, or a file beside the model file. Absent on an older backend. */
    card_source?: 'row' | 'file' | null
    /** Plain-English line per stored input, in stored order. */
    input_descriptions?: InputDescription[]
    evaluation: RegistryEvaluation
    /** Absent on an older backend; null when the model has no stored calls. */
    live_record?: RegistryLiveRecord | null
  }
  registry_status: string
  active_strategies: { strategy: string; mode: string; execution_mode: string }[] | null
  active_strategies_note: string
  evidence: {
    historical: Record<
      'held_out_auc' | 'precision_at_threshold' | 'top5_ranking' | 'net_return_after_costs' | 'drawdown',
      RegistryEvidenceItem
    >
    forward: RegistryEvidenceItem
  }
}

export interface RegistrySlot {
  slot_key: string
  horizon_days: number
  cap_tier: 'large' | 'midcap' | 'smallcap'
  research_status: string
  priority: number | null
  note: string | null
  version: number
  updated_at: string | null
  updated_by: string | null
  rank: number
  models: RegistryModel[]
}

export interface RegistrySlots {
  ordering: string
  slots: RegistrySlot[]
  unassigned: RegistryModel[]
  statuses: string[]
  status_note: string
}

export interface RegistrySlotChange {
  expected_version: number
  priority?: number | null
  research_status?: string
  note?: string | null
}

export interface LanePick {
  horizon_days: number
  lane: string
  run_no: number
  signal_day: string
  symbol: string
  cap: 'large' | 'mid' | 'small'
  cap_label: string
  rank: number | null
  score: number | null
  model_id: number | null
  model_version: string | null
  status: string
  entry_day: string | null
  entry_price: number | null
  exit_day: string | null
  exit_price: number | null
  exit_reason: string | null
  net_return: number | null
}

export interface LanePicks {
  note: string
  lanes: { horizon_days: number; lane: string; label: string; live: boolean }[]
  summary: {
    picks: number
    finished: number
    open: number
    wins: number
    mean_net_return: number | null
    /** Why the average is blank (fewer than 60 finished picks), or null when it is shown. */
    rates_note?: string | null
  }
  rows: LanePick[]
}

// Per-lane dashboard (owner only): history and forward results are kept apart.
export type LaneStatus = 'history_only' | 'forward_watching' | 'review_due' | 'inconclusive'

export interface LaneHistory {
  available: boolean
  label: string | null
  ranking: { mean_ic: number | null; lower_bound: number | null; days: number | null }
  after_cost: { mean_net_return: number | null; trades: number | null }
  benchmark_excess: number | null
  drawdown: number | null
  note: string | null
}

export interface LaneForward {
  picks: number
  completed: number
  open: number
  /** Matured picks with no usable price: picks = completed + open + unresolved. */
  unresolved?: number
  hit_rate: number | null
  mean_net_return: number | null
  benchmark_excess: number | null
  drawdown: number | null
  uncertainty: { low: number | null; high: number | null }
  sample_warning: string | null
  review: { due_after_sessions: number; sessions_done: number; state: 'not_due' | 'due' | 'done' }
}

export interface LaneSummary {
  slot_key: string
  horizon_days: number
  cap_group: 'large' | 'mid'
  research_only?: boolean
  model: { id: number; name: string; version: string } | null
  status: LaneStatus
  started_on: string | null
  sessions_recorded: number
  history: LaneHistory
  forward: LaneForward
}

export interface LanesResponse {
  note: string
  lanes: LaneSummary[]
}

// One forward report over the 5-, 10- and 15-day tests (owner only). Returns are fractions (0.012 = 1.2%).
export type HorizonModelRole = 'fold' | 'final' | 'prod' | 'unmarked'
export type HorizonQualificationState = 'qualified' | 'not_qualified' | 'not_run'
export type HorizonVerdictState = 'not_enough_days' | 'reading' | 'not_calculated'

export interface HorizonReportRow {
  key: string
  horizon_days: number
  cap_group: 'large' | 'mid' | 'small'
  source: 'h05' | 'lanes'
  run_no?: number
  model: {
    id: number
    name: string
    version: string
    role: HorizonModelRole
    role_recorded: boolean
    role_label: string
    daily_picks_allowed: boolean
  } | null
  qualification: { state: HorizonQualificationState; protocol: string; text: string }
  /** 10- and 15-day tests are research only (core/research_config). */
  research_only?: boolean
  forward: {
    matured_days: number
    picks: number
    finished: number
    /** Matured picks with no usable price: picks = finished + still open + unresolved. */
    unresolved?: number
    open?: number
    net_per_trade: number | null
    edge_vs_every_stock: number | null
    hit_rate: number | null
    /** Why the hit rate and net per trade are blank (too few days yet), or null when they are shown. */
    rates_note?: string | null
    nifty: { available: boolean; mean_return: number | null; windows: number; note: string | null }
  }
  verdict: { state: HorizonVerdictState; text: string; needed_days: number; rule: string }
}

export interface HorizonReport {
  note: string
  nifty_note: string
  edge_notes: string[]
  fold_model_note: string
  horizons: HorizonReportRow[]
}

export interface LanePickRow {
  signal_day: string
  symbol: string
  cap_group: string
  rank: number
  score: number | null
  model_version: string
  recorded_at: string
  status: string
  net_return: number | null
  excess_return: number | null
}

// ---- Portfolio > Reports: brain ideas by word / score / horizon / market mood (owner, read-only) ----
export interface IdeaReportRow {
  /** M2: the permanent stock id, read as of the entry day (a rename keeps it); null when unknown. Absent on an older backend. */
  security_id?: number | null
  /** M2: the symbol this stock has today (for linking a renamed stock); `symbol` stays the entry-time one. */
  current_symbol?: string | null
  /** M2: the model saved with the first day's decision; null = not recorded. */
  entry_model_version?: string | null
  /** M2: the WHY lines saved with the first day's decision; null = not recorded. */
  entry_why?: string[] | null
  /** #697: the first day's score horizon and recommendation answer. Absent on an older backend. */
  prediction_horizon_days?: number | null
  recommendation?: IdeaRecommendation | null
  symbol: string
  word: string
  entry_day: string
  entry_score: number | null
  score_band: string | null
  latest_score: number | null
  latest_word: string
  still_this_word: boolean
  horizon_days: number
  days_done: number
  days_left: number
  regime: string | null
  status: 'tracking' | 'due' | 'finished'
  sealed: boolean
  outcome: 'target' | 'stop' | 'timeout' | null
  return_pct: number | null
  best_pct: number | null
  worst_pct: number | null
  result_days: number | null
  // The owner's later overrule, shown on its own. `word` stays the word saved at signal time.
  overruled_word?: string | null
  overruled_at?: string | null
  overrule_reason?: string | null
}

export interface IdeaReport {
  from: string
  to: string
  sessions: number
  last_session: string | null
  rows: IdeaReportRow[]
  summary: {
    ideas: number
    tracking: number
    due: number
    finished: number
    still_this_word: number
    sealed_ideas: number
    results: { ideas: number; target: number; stop: number; timeout: number; avg_return_pct: number | null }
  }
  seal: { active: boolean; from: string | null; text: string; outcome_filter_hides_sealed: boolean }
  options: { words: string[]; bands: string[]; horizons: number[]; regimes: string[]; outcomes: string[] }
}

export interface IdeaReportQuery {
  from?: string
  to?: string
  word?: string[]
  band?: string[]
  horizon?: number[]
  regime?: string[]
  outcome?: string[]
  current_only?: boolean
}

// ---------------------------------------------------------------- billing --

export interface BillingSubscription {
  provider: string
  /** The provider's word: created, authenticated, active, pending, halted, paused, cancelled, completed. */
  status: string
  /** The end of the period already paid for (ISO time), or null. */
  paid_through: string | null
  /** The person asked to stop at the end of the paid period. */
  cancel_scheduled: boolean
  cancelled_at: string | null
}

/** GET /billing/me: the plan this person has right now, and the subscription behind it. */
export interface BillingMe {
  plan: 'free' | 'pro'
  stored_plan: string
  /** Pro was given by the owner (no payment). */
  complimentary: boolean
  provider: string
  sandbox: boolean
  subscription: BillingSubscription | null
}

export interface BillingPlans {
  plans: { key: string; name: string; features: Record<string, boolean>; price?: { amount_paise: number; currency: string; interval: string } }[]
  provider: string
  sandbox: boolean
  /** New upgrades are accepted (a separate switch from billing itself). */
  checkout_open: boolean
}

export interface BillingCheckout {
  provider: string
  subscription_id: string
  key_id: string | null
  completion_url: string | null
  completion_token: string | null
  price: { amount_paise: number; currency: string; interval: string }
}

// ---- Portfolio > Reports: brain ideas by word / score / horizon / market mood (owner, read-only) ----
export interface IdeaReportRow {
  symbol: string
  word: string
  entry_day: string
  entry_score: number | null
  score_band: string | null
  latest_score: number | null
  /** Post-release item 4 (#935): where each score was read from, "ledger" or "decision"; null = no score. Absent on an older server. */
  entry_score_source?: 'ledger' | 'decision' | null
  latest_score_source?: 'ledger' | 'decision' | null
  /** The trading day, model and age (trading days) of the latest score; null when there is none. */
  latest_score_session?: string | null
  latest_score_model?: string | null
  latest_score_age_sessions?: number | null
  latest_word: string
  still_this_word: boolean
  horizon_days: number
  days_done: number
  days_left: number
  regime: string | null
  status: 'tracking' | 'due' | 'finished'
  sealed: boolean
  outcome: 'target' | 'stop' | 'timeout' | null
  return_pct: number | null
  best_pct: number | null
  worst_pct: number | null
  result_days: number | null
}

export interface IdeaReport {
  mine_only?: boolean
  from: string
  to: string
  sessions: number
  last_session: string | null
  rows: IdeaReportRow[]
  summary: {
    ideas: number
    tracking: number
    due: number
    finished: number
    still_this_word: number
    sealed_ideas: number
    results: { ideas: number; target: number; stop: number; timeout: number; avg_return_pct: number | null }
  }
  seal: { active: boolean; from: string | null; text: string; outcome_filter_hides_sealed: boolean }
  options: { words: string[]; bands: string[]; horizons: number[]; regimes: string[]; outcomes: string[] }
}

export interface IdeaReportQuery {
  from?: string
  to?: string
  word?: string[]
  band?: string[]
  horizon?: number[]
  regime?: string[]
  outcome?: string[]
  current_only?: boolean
  /** Only stocks we hold or have sold (the server's default). False = every idea. */
  mine_only?: boolean
}

// ---- Groww holding score history (#686): GET /groww/history/{symbol}, owner only, read only ----
export interface GrowwHistoryModel {
  score: number
  name: string
  version: string | null
  horizon_days: number | null
  source: 'daily_marks' | 'stock_scores'
}
export interface GrowwHistorySession {
  session_date: string
  plan_day: number | null
  missing: boolean
  brain: { word: string; market_mode: string | null } | null
  model: GrowwHistoryModel | null
  delta: number | null
  new_segment: boolean
  action: { text: string; reason: string | null } | null
}
export interface GrowwHoldingHistory {
  holding: {
    item_id: number
    symbol: string
    isin: string | null
    start_date: string
    start_known: boolean
    held: boolean
    recommendation: { brain_decision_id: number | null; signal_id: number | null; state: string | null; research_experiment?: boolean; research_label?: string | null }
  } | null
  instrument: { id: number; symbol: string; name: string | null } | null
  analysis_available: boolean
  coverage_start: string | null
  latest: { session_date: string; brain: { word: string } | null; model: GrowwHistoryModel | null } | null
  sessions: GrowwHistorySession[]
}

/** How each recorded score of one stock was made (GET /ml/score-recipes/{symbol}, owner only; #616 row 8). */
export interface StockScoreRecipes {
  symbol: string
  /** One group per horizon (5, 10, 15 days, or null = horizon not recorded). Never mixed in one list. */
  groups: {
    horizon_days: number | null
    label: string
    rows: {
      id: number
      date: string
      horizon_days: number | null
      score: number
      source: string
      model: string | null
      recipe_id: string | null
      recipe_text: string
    }[]
  }[]
}

/** GET /admin/alert-health (#516): an urgent Telegram alert that did not get through. Owner only, read only.
 *  Never carries the message, the token, the chat id or the server's free-text reason. */
export interface AlertHealthRow {
  id: string
  /** 'gave_up' = retries used up; 'permanent' = Telegram refused it for a reason retrying cannot fix;
   *  'info_failed' = a routine message that failed (tried once, listed in Admin only, never on the banner). */
  state: 'gave_up' | 'permanent' | 'info_failed' | string
  /** The kind of alert: signal, order, fill, error, daily_summary or system. */
  event: string | null
  status: number | null
  attempts: number | null
  first_failed_at: string | null
  last_attempt_at: string | null
  /** A retry that a worker restart cut short (#518): reported as gave_up. */
  retry_lost: boolean
}

export interface AlertHealth {
  needs_attention: AlertHealthRow[]
  /** #517: every failure of the last 24 hours, newest first (still-retrying ones and failed routine messages too). */
  recent: AlertHealthRow[]
  /** #517: when a Telegram message last got through (UTC ISO), or null when none is recorded yet. */
  last_success_at: string | null
  /** V2-M06-T05 N2: emails that could not be sent in the last 24 hours (a count only). Absent on an older server. */
  email_failed_24h?: number
}

/** GET /brain/blocked-ideas (owner only): which limit held back the practice ideas, by rule, per day. */
export interface BlockedIdeasSummary {
  book: string
  blocked_total: number
  by_rule: Record<string, number>
  example_by_rule: Record<string, string>
  /** The sentence of each rule on each day (YYYY-MM-DD), so the numbers match the run shown. Absent on an older server. */
  example_by_rule_by_day?: Record<string, Record<string, string>>
  days: { day: string; blocked: number; by_rule: Record<string, number>; example_by_rule?: Record<string, string> }[]
  note?: string
}
