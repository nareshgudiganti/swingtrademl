// The one fictional Central Intelligence dataset. Every company, symbol, ISIN, price, score and person here is
// INVENTED for the M4 prototype (#320). Symbols end in a digit and ISINs start "INZZ" so none can be mistaken for a
// real listing. Deterministic (seeded), so every reload and every screen sees the same numbers.

import type {
  CentralIntel,
  DailyIntel,
  DataSource,
  Horizon,
  IdeaWord,
  MarketDay,
  MarketMode,
  ModelCard,
  Security,
} from './types'

export const SESSIONS = [
  '2026-11-23', '2026-11-25', '2026-11-26', '2026-11-27', '2026-11-30',
  '2026-12-01', '2026-12-02', '2026-12-03', '2026-12-04', '2026-12-07',
]
const HOLIDAYS = ['2026-11-24']

/** Seeded random numbers (mulberry32): same sequence every run. */
function rng(seed: number) {
  let a = seed >>> 0
  return () => {
    a = (a + 0x6d2b79f5) >>> 0
    let t = a
    t = Math.imul(t ^ (t >>> 15), t | 1)
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

const round = (n: number, d = 2) => Math.round(n * 10 ** d) / 10 ** d
const clamp01 = (n: number) => Math.max(0.05, Math.min(0.95, n))

type Spec = Security & {
  start: number
  drift: number
  vol: number
  base: number
  trend: number
  staleFrom?: string
  noFundamentals?: boolean
  newsMissingFrom?: string
  unscored?: string
}

const SPECS: Spec[] = [
  { security_id: 1001, isin: 'INZZ10010001', symbol: 'ORBIT1', name: 'Orbit Fabrics', sector: 'Textiles', cap: 'Small', former_symbols: [], broker_name: 'ORBIT FABRICS LTD', listed_on: '2014-03-11', start: 212, drift: 0.009, vol: 0.012, base: 0.62, trend: 0.014 },
  { security_id: 1002, isin: 'INZZ10020002', symbol: 'KESTR1', name: 'Kestrel Power Grid', sector: 'Utilities', cap: 'Large', former_symbols: [], broker_name: 'KESTREL POWER GRID LTD', listed_on: '2006-08-02', start: 1418, drift: 0.013, vol: 0.006, base: 0.7, trend: -0.004 },
  { security_id: 1003, isin: 'INZZ10030003', symbol: 'LUMEN2', name: 'Lumen Diagnostics', sector: 'Healthcare', cap: 'Mid', former_symbols: [], broker_name: 'LUMEN DIAGNOSTICS LTD', listed_on: '2011-01-19', start: 876, drift: 0.011, vol: 0.006, base: 0.76, trend: -0.022 },
  { security_id: 1004, isin: 'INZZ10040004', symbol: 'VALEX1', name: 'Valex Steelworks', sector: 'Metals', cap: 'Mid', former_symbols: [], broker_name: 'VALEX STEELWORKS LTD', listed_on: '2009-05-27', start: 344, drift: -0.014, vol: 0.008, base: 0.48, trend: -0.012 },
  { security_id: 1005, isin: 'INZZ10050005', symbol: 'TIDAL3', name: 'Tidal Ports & Logistics', sector: 'Logistics', cap: 'Large', former_symbols: ['TIDALP1'], broker_name: 'TIDAL PORTS AND LOGISTICS', listed_on: '2004-11-15', start: 2290, drift: 0.003, vol: 0.009, base: 0.64, trend: 0.004 },
  { security_id: 1006, isin: 'INZZ10060006', symbol: 'MARIG1', name: 'Marigold Foods', sector: 'FMCG', cap: 'Mid', former_symbols: [], broker_name: 'MARIGOLD FOODS PVT', listed_on: '2017-07-04', start: 512, drift: 0.002, vol: 0.007, base: 0.58, trend: 0.006, noFundamentals: true },
  { security_id: 1007, isin: 'INZZ10070007', symbol: 'QUILL1', name: 'Quill Software Labs', sector: 'IT Services', cap: 'Small', former_symbols: [], broker_name: 'QUILL SOFTWARE LABS', listed_on: '2019-02-21', start: 158, drift: 0.006, vol: 0.015, base: 0.66, trend: 0.008, staleFrom: '2026-12-04' },
  { security_id: 1008, isin: 'INZZ10080008', symbol: 'NIMBU1', name: 'Nimbus Aero Parts', sector: 'Capital Goods', cap: 'Small', former_symbols: [], broker_name: 'NIMBUS AERO PARTS', listed_on: '2026-11-20', start: 96, drift: 0.01, vol: 0.025, base: 0.5, trend: 0, unscored: 'Listed on 20 Nov 2026. The model needs about 60 sessions of prices before it can score a stock.' },
  { security_id: 1009, isin: 'INZZ10090009', symbol: 'SAFFR1', name: 'Saffron Housing Finance', sector: 'Finance', cap: 'Mid', former_symbols: [], broker_name: 'SAFFRON HOUSING FIN', listed_on: '2012-09-30', start: 731, drift: -0.006, vol: 0.01, base: 0.66, trend: 0.003 },
  { security_id: 1010, isin: 'INZZ10100010', symbol: 'CEDAR1', name: 'Cedar Agro Chem', sector: 'Chemicals', cap: 'Small', former_symbols: [], broker_name: 'CEDAR AGRO CHEM LTD', listed_on: '2015-12-08', start: 289, drift: 0.001, vol: 0.011, base: 0.52, trend: 0.002, newsMissingFrom: '2026-12-03' },
]

const MARKET_SPEC: Record<string, { mode: MarketMode; reason: string; late?: boolean }> = {
  '2026-11-26': { mode: 'NO_NEW_TRADES', reason: 'The market index data arrived late, so the brain could not check the market. No new trades until it can.', late: true },
  '2026-11-30': { mode: 'DEFENSIVE', reason: 'More stocks fell than rose for three days. New ideas are held back to watching.' },
  '2026-12-01': { mode: 'DEFENSIVE', reason: 'Still more stocks falling than rising. New ideas are held back to watching.' },
}

export const MODELS: ModelCard[] = [
  { model_id: '5d-v2', name: '5-day ranker, version 2', horizon: 5, status: 'retired', trained_on: { from: '2019-01-01', to: '2026-03-31' }, recipe_sha: '3f9a1c2', approved: { by: 'Owner', on: '2026-10-10' }, used_from: '2026-10-14', used_until: '2026-11-26', evidence_id: 'ev-5d-v2', plain: 'Ranked stocks by how likely they were to rise over the next 5 sessions. Replaced by version 3.' },
  { model_id: '5d-v3', name: '5-day ranker, version 3', horizon: 5, status: 'in_use', trained_on: { from: '2019-01-01', to: '2026-09-30' }, recipe_sha: '8b27e40', approved: { by: 'Owner', on: '2026-11-25' }, used_from: '2026-11-27', used_until: null, evidence_id: 'ev-5d-v3', plain: 'Same idea as version 2, trained on six more months of data and with company results added.' },
  { model_id: '15d-r1', name: '15-day research model', horizon: 15, status: 'research', trained_on: { from: '2018-01-01', to: '2026-09-30' }, recipe_sha: 'c41d9e7', approved: null, used_from: '2026-11-01', used_until: null, evidence_id: 'ev-15d-r1', plain: 'Being tested. It looks 15 sessions ahead. Its scores are recorded but never turned into ideas.' },
  { model_id: '10d-r0', name: '10-day research model', horizon: 10, status: 'retired', trained_on: { from: '2018-01-01', to: '2026-06-30' }, recipe_sha: '0a6e5b1', approved: null, used_from: null, used_until: '2026-11-04', evidence_id: 'ev-10d-r0', plain: 'Stopped: it did no better than picking every stock.' },
]

function modelFor(session: string, horizon: Horizon): ModelCard {
  return MODELS.find(
    (m) => m.horizon === horizon && (!m.used_from || session >= m.used_from) && (!m.used_until || session <= m.used_until),
  )!
}

function wordFor(score: number, mode: MarketMode, cautious: boolean): IdeaWord {
  let w: IdeaWord = score >= 0.72 ? 'TRADE' : score >= 0.6 ? 'WATCH' : score >= 0.45 ? 'WAIT' : 'AVOID'
  // Decisions only move toward caution: a cautious market, research model or stale data never allows a TRADE.
  if (w === 'TRADE' && (mode !== 'NORMAL' || cautious)) w = 'WATCH'
  return w
}

function buildIntel(): { intel: DailyIntel[]; market: MarketDay[] } {
  const intel: DailyIntel[] = []
  const closes = new Map<number, number[]>()
  for (const s of SPECS) {
    const r = rng(s.security_id)
    const out: number[] = []
    let c = s.start
    for (let i = 0; i < SESSIONS.length; i++) {
      if (i > 0) c = c * (1 + s.drift + s.vol * (r() - 0.5) * 2)
      out.push(round(c))
    }
    closes.set(s.security_id, out)
  }

  const market: MarketDay[] = SESSIONS.map((d, i) => {
    const ups = SPECS.filter((s) => i > 0 && closes.get(s.security_id)![i]! > closes.get(s.security_id)![i - 1]!).length
    const spec = MARKET_SPEC[d]
    return {
      session: d,
      mode: spec?.mode ?? 'NORMAL',
      reason: spec?.reason ?? `Steady market: ${ups} of ${SPECS.length} stocks rose. New ideas are allowed within the usual limits.`,
      index_change_pct: round(((ups - SPECS.length / 2) / SPECS.length) * 1.6, 2),
      index_feed_late: spec?.late ?? false,
    }
  })

  for (const horizon of [5, 15] as Horizon[]) {
    SESSIONS.forEach((d, i) => {
      const mode = market[i]!.mode
      const rows: DailyIntel[] = SPECS.map((s) => {
        const r = rng(s.security_id * 31 + i * 7 + horizon)
        const series = closes.get(s.security_id)!
        const stale = s.staleFrom !== undefined && d >= s.staleFrom
        const lastGood = stale ? SESSIONS[SESSIONS.indexOf(s.staleFrom!) - 1]! : d
        const close = stale ? series[SESSIONS.indexOf(lastGood)]! : series[i]!
        const change = i === 0 || stale ? null : round(((series[i]! - series[i - 1]!) / series[i - 1]!) * 100, 2)
        const missing: DataSource[] = []
        if (stale) missing.push('prices')
        if (s.noFundamentals) missing.push('fundamentals')
        if (s.newsMissingFrom && d >= s.newsMissingFrom) missing.push('news')
        const m = modelFor(d, horizon)
        const research = m.status === 'research'
        const score = s.unscored ? null : round(clamp01(s.base + s.trend * i + (r() - 0.5) * 0.04 + (horizon === 15 ? -0.03 : 0)), 3)
        const fiveAgo = series[Math.max(0, i - 5)]!
        const move = round(((series[i]! - fiveAgo) / fiveAgo) * 100, 1)
        const reasons: string[] = []
        if (score !== null) {
          reasons.push(move >= 0 ? `Up ${move}% over the last 5 sessions.` : `Down ${Math.abs(move)}% over the last 5 sessions.`)
          if (s.trend > 0.005) reasons.push('Its score has been rising day by day.')
          if (s.trend < -0.005) reasons.push('Its score has been slipping day by day.')
        }
        if (stale) reasons.push(`No new price since ${lastGood}, so it cannot be a trade today.`)
        if (s.noFundamentals) reasons.push('Company results are not available, so the score uses price data only.')
        if (research) reasons.push('Research model: recorded for testing, never an idea.')
        return {
          session: d,
          security_id: s.security_id,
          horizon,
          close,
          change_pct: change,
          score,
          no_score_reason: s.unscored ?? null,
          rank: null,
          of: 0,
          word: score === null ? null : wordFor(score, mode, research || stale),
          reasons,
          model_id: m.model_id,
          research_only: research,
          missing,
          freshness: {
            prices_as_of: lastGood,
            fundamentals_as_of: s.noFundamentals ? null : '2026-11-14',
            news_as_of: s.newsMissingFrom && d >= s.newsMissingFrom ? '2026-12-02' : d,
          },
          snapshot_id: `snap-${d.replaceAll('-', '')}`,
        }
      })
      const scored = rows.filter((x) => x.score !== null).sort((a, b) => b.score! - a.score! || a.security_id - b.security_id)
      scored.forEach((x, k) => {
        x.rank = k + 1
      })
      for (const x of rows) x.of = scored.length
      intel.push(...rows)
    })
  }
  return { intel, market }
}

const built = buildIntel()

export const CENTRAL: CentralIntel = {
  generated_note: 'Fictional data for the TradeMind M4 prototype. Not real companies, prices, people or advice.',
  sessions: SESSIONS,
  holidays: HOLIDAYS,
  securities: SPECS.map(({ start: _s, drift: _d, vol: _v, base: _b, trend: _t, staleFrom: _sf, noFundamentals: _nf, newsMissingFrom: _nm, unscored: _u, ...sec }) => sec),
  intel: built.intel,
  market: built.market,
  models: MODELS,
  evidence: [
    { evidence_id: 'ev-5d-v2', model_id: '5d-v2', period: { from: '2026-10-14', to: '2026-11-26' }, picks: 61, needed_picks: 100, hit_rate: 0.49, avg_return_pct: 0.2, baseline_avg_return_pct: 0.3, verdict: 'does_not_beat', note: 'After costs it did slightly worse than buying every stock. That is why it was replaced.' },
    { evidence_id: 'ev-5d-v3', model_id: '5d-v3', period: { from: '2026-11-27', to: '2026-12-07' }, picks: 14, needed_picks: 100, hit_rate: 0.57, avg_return_pct: 0.6, baseline_avg_return_pct: 0.4, verdict: 'not_enough_yet', note: 'Early results look better than the baseline, but 14 picks is far too few to trust. 100 are needed.' },
    { evidence_id: 'ev-15d-r1', model_id: '15d-r1', period: { from: '2026-11-01', to: '2026-12-07' }, picks: 22, needed_picks: 100, hit_rate: 0.45, avg_return_pct: 0.9, baseline_avg_return_pct: 1.1, verdict: 'research_only', note: 'Recorded for research. Most of its 15-session windows have not finished yet.' },
    { evidence_id: 'ev-10d-r0', model_id: '10d-r0', period: { from: '2026-09-01', to: '2026-11-04' }, picks: 118, needed_picks: 100, hit_rate: 0.44, avg_return_pct: -0.3, baseline_avg_return_pct: 0.5, verdict: 'does_not_beat', note: 'Enough picks to judge: it lost to the baseline, so it was stopped.' },
  ],
  positions: [
    { id: 'p1', user: 'owner', security_id: 1001, entry_session: '2026-12-01', qty: 120 },
    { id: 'p2', user: 'owner', security_id: 1003, entry_session: '2026-11-25', qty: 30 },
    { id: 'p3', user: 'owner', security_id: 1009, entry_session: '2026-12-03', qty: 35 },
    { id: 'p4', user: 'owner', security_id: 1002, entry_session: '2026-11-23', qty: 18 },
    { id: 'p5', user: 'owner', security_id: 1004, entry_session: '2026-11-25', qty: 75 },
    { id: 'p6', user: 'member', security_id: 1002, entry_session: '2026-11-27', qty: 7 },
    { id: 'p7', user: 'member', security_id: 1010, entry_session: '2026-12-02', qty: 34 },
    { id: 'p8', user: 'tester', security_id: 1005, entry_session: '2026-11-30', qty: 4 },
  ],
  starting_cash: 1_000_000,
  groww: [
    { id: 'g1', broker_name: 'ORBIT FABRICS LTD', broker_symbol: 'ORBIT1', isin: 'INZZ10010001', qty: 40, avg_price: 205.5, match: { security_id: 1001, how: 'isin' } },
    { id: 'g2', broker_name: 'TIDAL PORTS AND LOGISTICS', broker_symbol: 'TIDALP1', isin: null, qty: 3, avg_price: 2210, match: { security_id: 1005, how: 'former_symbol' } },
    { id: 'g3', broker_name: 'MARIGOLD FOODS PVT', broker_symbol: 'MARIGOLD', isin: null, qty: 12, avg_price: 498, match: { security_id: 1006, how: 'name_needs_confirm' } },
    { id: 'g4', broker_name: 'ZENITH PAPER MILLS', broker_symbol: 'ZENPAP', isin: 'INZZ99990099', qty: 50, avg_price: 61.2, match: { security_id: null, how: 'unmatched' } },
    { id: 'g5', broker_name: 'KESTREL POWER GRID LTD', broker_symbol: 'KESTR1', isin: 'INZZ10020002', qty: 6, avg_price: 1388, match: { security_id: 1002, how: 'isin' } },
  ],
  groww_imported_at: '2026-12-07 19:05 IST (fictional file)',
  watchlist: [
    { user: 'owner', security_id: 1001, added_session: '2026-11-25', note: 'Score rising' },
    { user: 'owner', security_id: 1007, added_session: '2026-11-27', note: 'Watch the price feed' },
    { user: 'owner', security_id: 1008, added_session: '2026-11-30', note: 'New listing' },
    { user: 'owner', security_id: 1006, added_session: '2026-12-01', note: '' },
    { user: 'tester', security_id: 1005, added_session: '2026-11-26', note: '' },
    { user: 'member', security_id: 1002, added_session: '2026-11-23', note: 'Big and steady' },
    { user: 'member', security_id: 1009, added_session: '2026-11-30', note: '' },
    { user: 'free', security_id: 1003, added_session: '2026-12-02', note: '' },
  ],
  feeds: [
    { source: 'prices', last_ok: '2026-12-07 18:40 IST', expected_by: '18:30 IST', state: 'late', covers: '9 of 10 stocks. Quill Software Labs has had no new price since 3 Dec.' },
    { source: 'index', last_ok: '2026-12-07 18:32 IST', expected_by: '18:30 IST', state: 'fresh', covers: 'Market index. Arrived late on 26 Nov, which stopped new trades that day.' },
    { source: 'fundamentals', last_ok: '2026-12-04 21:00 IST', expected_by: 'weekly', state: 'fresh', covers: '9 of 10 stocks. Marigold Foods has no company results on file.' },
    { source: 'news', last_ok: '2026-12-05 07:10 IST', expected_by: 'daily 07:00 IST', state: 'failed', covers: 'The news source timed out on 6 and 7 Dec.' },
  ],
  jobs: [
    { job: 'daily_ingest', plain: 'Load the day\'s prices', last_run: '2026-12-07 18:40 IST', result: 'ok', note: '1 stock had no new price.' },
    { job: 'brain_nightly', plain: 'Brain run: scores and ideas', last_run: '2026-12-07 19:00 IST', result: 'ok', note: '9 stocks scored, 1 too new to score.' },
    { job: 'research_15d', plain: 'Record the 15-day research scores', last_run: '2026-12-07 19:10 IST', result: 'ok', note: 'Research only.' },
    { job: 'news_fetch', plain: 'Fetch company news', last_run: '2026-12-07 07:00 IST', result: 'failed', note: 'Source timed out.' },
    { job: 'groww_import', plain: 'Read new Groww files', last_run: '2026-12-07 19:05 IST', result: 'ok', note: '5 rows: 3 matched, 1 needs a person, 1 not in our list.' },
    { job: 'paper_forward', plain: 'Paper forward test', last_run: '—', result: 'skipped', note: 'Switched off.' },
  ],
  switches: [
    { id: 'brain_practice', label: 'Brain in practice mode (paper only)', on: true, who_can_change: 'Owner' },
    { id: 'paper_forward', label: 'Paper forward test', on: false, who_can_change: 'Owner' },
    { id: 'research_to_testers', label: 'Testers can see research scores', on: true, who_can_change: 'Owner' },
    { id: 'groww_tracker', label: 'Groww Tracker for everyone', on: true, who_can_change: 'Owner' },
    { id: 'live_trading', label: 'Real-money trading', on: false, who_can_change: 'Owner only, after the manual-approval trial' },
  ],
  audit: [
    { at: '2026-12-07 19:06', who: 'system', what: 'Groww import: 1 row waiting for a person to confirm (MARIGOLD FOODS PVT).' },
    { at: '2026-11-27 09:00', who: 'Owner', what: 'Switched the 5-day model from version 2 to version 3.' },
    { at: '2026-11-26 18:45', who: 'system', what: 'Index data late: market set to No new trades for the day.' },
    { at: '2026-11-25 16:40', who: 'Owner', what: 'Approved 5-day ranker version 3 (recipe 8b27e40).' },
  ],
  people: [
    { user: 'owner', display: 'Owner (you)', plan: 'Owner', joined: '2026-09-01' },
    { user: 'tester', display: 'T. Tester', plan: 'Tester', joined: '2026-11-10' },
    { user: 'member', display: 'M. Member', plan: 'Pro', joined: '2026-11-18' },
    { user: 'free', display: 'F. Free', plan: 'Free', joined: '2026-12-02' },
  ],
}
