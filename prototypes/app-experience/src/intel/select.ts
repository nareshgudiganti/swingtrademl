// Pure reads over the one dataset. Every screen uses these, so two screens can never disagree about a number.
// Each read takes an as-of session and never looks past it (no look-ahead, the brain's own rule).

import type { IntelRecord, StockIntelligenceDetail } from '../../../../frontend/src/api/stockIntelligence'
import { CENTRAL } from './central'
import { LIMITS } from './roles'
import type { DailyIntel, HoldingWord, Horizon, MarketDay, PaperPosition, Role, Security } from './types'

/** The brain's trading plan (CLAUDE.md risk rules): +8% target, −4% stop, half out at +5%, 15 sessions at most. */
export const PLAN = { target_pct: 8, stop_pct: 4, half_out_pct: 5, max_sessions: 15 }

const C = CENTRAL
const idx = (d: string) => C.sessions.indexOf(d)

export const security = (id: number): Security => C.securities.find((s) => s.security_id === id)!
export const bySymbol = (sym: string): Security | undefined =>
  C.securities.find((s) => s.symbol === sym || s.former_symbols.includes(sym))
export const latestSession = () => C.sessions[C.sessions.length - 1]!

export function rowFor(id: number, session: string, horizon: Horizon = 5): DailyIntel | undefined {
  return C.intel.find((r) => r.security_id === id && r.session === session && r.horizon === horizon)
}

export function dayRows(session: string, horizon: Horizon = 5): DailyIntel[] {
  return C.intel
    .filter((r) => r.session === session && r.horizon === horizon)
    .sort((a, b) => (a.rank ?? 999) - (b.rank ?? 999) || a.security_id - b.security_id)
}

export function historyFor(id: number, asOf: string, horizon: Horizon = 5): DailyIntel[] {
  return C.intel.filter((r) => r.security_id === id && r.horizon === horizon && r.session <= asOf)
}

export const marketOn = (session: string): MarketDay => C.market.find((m) => m.session === session)!
export const model = (id: string) => C.models.find((m) => m.model_id === id)!
export const evidenceFor = (modelId: string) => C.evidence.find((e) => e.model_id === modelId)!

/** How fresh one input is on the as-of day, in words a screen can show. */
export function freshnessState(row: DailyIntel, source: 'prices' | 'fundamentals' | 'news'): 'fresh' | 'stale' | 'missing' {
  const at = row.freshness[`${source}_as_of` as const]
  if (at === null) return 'missing'
  if (source === 'fundamentals') return 'fresh' // quarterly: any result on file counts
  return at < row.session ? 'stale' : 'fresh'
}

// ------------------------------------------------------------------ paper positions --

export interface PositionView extends PaperPosition {
  entry_price: number
  price: number
  return_pct: number
  sessions_held: number
  half_out_session: string | null
  exit_session: string | null
  exit_reason: 'target' | 'stop' | 'time' | null
  exit_price: number | null
  word: HoldingWord | null
  word_why: string
  realised: number
  unrealised: number
}

const closeOn = (id: number, d: string) => rowFor(id, d)!.close!

export function positionView(p: PaperPosition, asOf: string): PositionView {
  const entry = closeOn(p.security_id, p.entry_session)
  const start = idx(p.entry_session)
  let half: string | null = null
  let exit: string | null = null
  let reason: PositionView['exit_reason'] = null
  for (let i = start + 1; i <= idx(asOf); i++) {
    const d = C.sessions[i]!
    const r = ((closeOn(p.security_id, d) - entry) / entry) * 100
    if (!half && r >= PLAN.half_out_pct) half = d
    if (r >= PLAN.target_pct) { exit = d; reason = 'target'; break }
    if (r <= -PLAN.stop_pct) { exit = d; reason = 'stop'; break }
    if (i - start >= PLAN.max_sessions) { exit = d; reason = 'time'; break }
  }
  const priceDay = exit ?? asOf
  const price = closeOn(p.security_id, priceDay)
  const ret = ((price - entry) / entry) * 100
  const halfQty = half ? Math.floor(p.qty / 2) : 0
  const halfPrice = half ? closeOn(p.security_id, half) : 0
  const realisedHalf = half ? halfQty * (halfPrice - entry) : 0
  const restQty = p.qty - halfQty
  const realised = exit ? realisedHalf + restQty * (price - entry) : realisedHalf
  const unrealised = exit ? 0 : restQty * (price - entry)
  const today = rowFor(p.security_id, asOf)!
  let word: HoldingWord | null = null
  let why = ''
  if (!exit) {
    if (today.word === 'AVOID') { word = 'EXIT'; why = 'The brain no longer likes this stock.' }
    else if (half === asOf) { word = 'REDUCE'; why = `Up ${PLAN.half_out_pct}%: the plan sells half today.` }
    else if (ret <= -(PLAN.stop_pct - 1.5)) { word = 'MONITOR'; why = `Getting close to the −${PLAN.stop_pct}% stop.` }
    else { word = 'HOLD'; why = half ? 'Half already sold at +5%. Holding the rest for +8%.' : 'On plan. Nothing to do.' }
  }
  return {
    ...p,
    entry_price: entry,
    price,
    return_pct: Math.round(ret * 100) / 100,
    sessions_held: idx(priceDay) - start,
    half_out_session: half,
    exit_session: exit,
    exit_reason: reason,
    exit_price: exit ? price : null,
    word,
    word_why: why,
    realised: Math.round(realised * 100) / 100,
    unrealised: Math.round(unrealised * 100) / 100,
  }
}

export function positionsFor(user: Role, asOf: string): PositionView[] {
  return C.positions.filter((p) => p.user === user && p.entry_session <= asOf).map((p) => positionView(p, asOf))
}

export interface PortfolioSummary {
  cash: number
  holdings_value: number
  value: number
  realised: number
  unrealised: number
  open: PositionView[]
  closed: PositionView[]
  equity: { session: string; value: number }[]
}

/** One definition of profit and loss (TARGET-ARCH G12): realised = sold parts, unrealised = still held, at closes. */
export function portfolio(user: Role, asOf: string): PortfolioSummary {
  const summary = (d: string) => {
    const ps = positionsFor(user, d)
    let cash = C.starting_cash
    let holdings = 0
    for (const p of ps) {
      cash -= p.qty * p.entry_price
      const halfQty = p.half_out_session ? Math.floor(p.qty / 2) : 0
      if (p.half_out_session) cash += halfQty * closeOn(p.security_id, p.half_out_session)
      if (p.exit_session) cash += (p.qty - halfQty) * p.price
      else holdings += (p.qty - halfQty) * p.price
    }
    return { ps, cash: Math.round(cash * 100) / 100, holdings: Math.round(holdings * 100) / 100 }
  }
  const now = summary(asOf)
  const realised = now.ps.reduce((a, p) => a + p.realised, 0)
  const unrealised = now.ps.reduce((a, p) => a + p.unrealised, 0)
  return {
    cash: now.cash,
    holdings_value: now.holdings,
    value: Math.round((now.cash + now.holdings) * 100) / 100,
    realised: Math.round(realised * 100) / 100,
    unrealised: Math.round(unrealised * 100) / 100,
    open: now.ps.filter((p) => !p.exit_session),
    closed: now.ps.filter((p) => p.exit_session),
    equity: C.sessions.filter((d) => d <= asOf).map((d) => {
      const s = summary(d)
      return { session: d, value: Math.round((s.cash + s.holdings) * 100) / 100 }
    }),
  }
}

// ------------------------------------------------------------------ idea report --

export interface IdeaOutcome { session: string; security_id: number; score: number; outcome_pct: number | null }

/** Every 5-day TRADE idea up to the as-of day, with its return after 5 sessions (null until they have passed),
 *  against the every-stock baseline over the same sessions. Before costs; the real report must say so too. */
export function ideaReport(asOf: string) {
  const last = idx(asOf)
  const ideas: IdeaOutcome[] = C.intel
    .filter((r) => r.horizon === 5 && r.word === 'TRADE' && r.session <= asOf)
    .map((r) => {
      const end = idx(r.session) + 5
      const out = end <= last ? ((closeOn(r.security_id, C.sessions[end]!) - r.close!) / r.close!) * 100 : null
      return { session: r.session, security_id: r.security_id, score: r.score!, outcome_pct: out === null ? null : Math.round(out * 100) / 100 }
    })
  const done = ideas.filter((i) => i.outcome_pct !== null)
  const base = done.map((i) => {
    const s = idx(i.session)
    const rs = C.securities.map((sec) => (closeOn(sec.security_id, C.sessions[s + 5]!) - closeOn(sec.security_id, i.session)) / closeOn(sec.security_id, i.session))
    return (rs.reduce((a, b) => a + b, 0) / rs.length) * 100
  })
  const avg = (xs: number[]) => (xs.length ? Math.round((xs.reduce((a, b) => a + b, 0) / xs.length) * 100) / 100 : null)
  return {
    ideas,
    finished: done.length,
    hit_rate: done.length ? done.filter((i) => i.outcome_pct! > 0).length / done.length : null,
    avg_pct: avg(done.map((i) => i.outcome_pct!)),
    baseline_avg_pct: avg(base),
  }
}

// ------------------------------------------------------------------ #390 contract --

function record(r: DailyIntel, n: number): IntelRecord {
  const m = model(r.model_id)
  return {
    source: 'horizon_record',
    provenance: { table: 'fictional_intel', id: n, snapshot_id: r.snapshot_id },
    session_date: r.session,
    horizon_days: r.horizon,
    decision: r.word,
    decision_hidden: false,
    reason: r.reasons[0] ?? r.no_score_reason,
    score: r.score,
    model: { id: C.models.indexOf(m) + 1, name: m.name, version: m.model_id },
    policy_code: null,
    plan: r.horizon === 15 ? { target_pct: PLAN.target_pct / 100, stop_pct: PLAN.stop_pct / 100, half_out_pct: PLAN.half_out_pct / 100 } : null,
    revision: 1,
    research_only: r.research_only,
    scan_key: null,
    input_cutoff: r.freshness.prices_as_of,
    due_session: C.sessions[idx(r.session) + r.horizon] ?? null,
    evidence_status: r.research_only ? 'unvalidated' : 'insufficient',
    evidence_reason: evidenceFor(r.model_id).note,
    actionable: !r.research_only && r.word === 'TRADE',
    label: r.research_only ? 'Research only' : 'Practice idea',
  }
}

/** The dataset served as the shipped #390 detail contract, trimmed by role the way the real endpoint trims it. */
export function intelDetail(id: number, asOf: string, role: Role): StockIntelligenceDetail {
  const s = security(id)
  const lim = LIMITS[role]
  const today = rowFor(id, asOf)!
  const horizons: StockIntelligenceDetail['horizons'] = {}
  for (const h of (lim.seesResearch ? [5, 15] : [5]) as (5 | 15)[]) {
    let hist = historyFor(id, asOf, h)
    if (lim.historySessions) hist = hist.slice(-lim.historySessions)
    const recs = hist.map((r, i) => record(r, id * 100 + i))
    horizons[String(h) as '5' | '15'] = {
      horizon_days: h,
      research_only: h !== 5,
      status: recs.length ? 'recorded' : 'no_record',
      latest: recs[recs.length - 1] ?? null,
      latest_is_latest_session: true,
      record_history: recs,
      score_history: [],
      outcomes: { research_records: [] },
      truncated: lim.historySessions !== null,
    }
  }
  return {
    identity: { security_id: s.security_id, symbol: s.symbol, name: s.name, status: 'active', isin: s.isin },
    context: {
      state: freshnessState(today, 'prices') === 'fresh' ? 'fresh' : 'stale',
      latest_bar_date: today.freshness.prices_as_of,
      latest_close: today.close,
      latest_closed_session: asOf,
      source: 'fictional',
    },
    window: { since: C.sessions[0]!, until: asOf, max_sessions: lim.historySessions ?? C.sessions.length, limit_per_list: 50 },
    horizons,
    limitations: lim.historySessions ? [`The ${role} plan shows the last ${lim.historySessions} sessions.`] : [],
    audience: role === 'owner' ? 'owner' : 'member',
  }
}
