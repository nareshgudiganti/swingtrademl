// The pieces of the new look's stock page and its full-analysis page (stockpage.css). Display only: everything
// comes from the brain's latest run, the stored candles, the daily score trail and the plain-words brief.

import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'

import { api } from '../api/client'
import { NotInPlan, useRouteAccess, useRouteQuery } from '../lib/capabilities'
import { usePlan } from '../lib/plan'
import type { BrainDecision, BrainRun, PriceSnapshot, ScoreTrend } from '../api/types'
import { useStockBrief } from './beginner/api'
import { NO_EVENTS } from './beginner/UpcomingEvents'
import type { StockBriefData } from './beginner/types'
import { safeChanges, stepDetail } from './stepDetails'
import { brainSteps, stopOf, type BrainStep } from './brainSteps'
import { NOTHING_STORED, nextReview, SCORE_IS_NOT_PERMISSION, whyNotTrade } from './whyNotTrade'
import { ideaChange, ordinal, useChanges, type IdeaChange } from './changes'
import { useSymbolCaps } from './cap'
import { closeDateText } from './closeDate'
import { finalWord, ROOM_NOTE, shownWord } from './live'
import { experimentNote, isActionable, isExperiment, isExperimentTrade } from './recommendation'
import { decisionScore, scoreMove, scorePoints, scoreRank, withoutScorePercent, SCORE_HINT } from './scoreText'
import { dayLabel } from './pricesAge'
import { halfOutPrice, halfText } from './tradingRules'
import { inr } from './ui'
import { wordLabel, wordTagColor } from './vocab'
import './stockpage.css'

// ------------------------------------------------------------------ data --

/** One day's score. `model` is the model that gave it ("swing_classifier_smallcap:v1"); null/absent = not recorded. */
export type TrailPoint = { date: string; score: number; model?: string | null }

// A score only means something next to scores from the SAME model: the daily trail is written by each cap tier's
// own model, the brain's number comes from the one model it always loads. Those can differ for one stock (KEC:
// 81 in the trail, 77 from the brain on the same day), so they are never joined into one line.
const NO_MODEL = 'model not recorded'

/** "swing_classifier_smallcap:v1" and "swing_classifier_smallcap v1" are the same model; null when not recorded. */
export function modelKey(m: string | null | undefined): string | null {
  const s = (m ?? '').replace(/:/g, ' ').replace(/\s+/g, ' ').trim().toLowerCase()
  return s ? s : null
}

/** The model's name and version as shown to people, or "model not recorded". */
export function modelLabel(m: string | null | undefined): string {
  const s = (m ?? '').replace(/:/g, ' ').replace(/\s+/g, ' ').trim()
  return s || NO_MODEL
}

/** True only when both sides name a model and it is the same one. A missing name never matches. */
export function sameModel(a: string | null | undefined, b: string | null | undefined): boolean {
  const ka = modelKey(a)
  return ka != null && ka === modelKey(b)
}

/** The model the brain's stored lines name ("The active model (swing_classifier v2) scores ..."), or null when
 *  the decision does not say (holdings, and ideas below the buy level, carry no model name).
 *  DISPLAY TEXT ONLY: it is read from an explanation, so it is never used to decide whether two scores may be
 *  joined or compared. That needs a structured score_model field captured when the score is made. */
export function brainModelOf(d: BrainDecision): string | null {
  for (const r of d.reasons ?? []) {
    const m = /active model \(([^)]+)\)/i.exec(r)
    if (m?.[1]) return m[1]
  }
  return null
}

/** The model behind a daily trail: the latest day's model (null when that day did not record one). */
export const trailModel = (trail: TrailPoint[]): string | null => trail.at(-1)?.model ?? null

/** Where a score line came from: the brain's own stored scores, or the cap-tier daily check (a separate model). */
export type TrailSource = 'brain' | 'daily'

const toTrail = (rows?: { date: string; score: number; model_version: string | null }[]): TrailPoint[] =>
  (rows ?? []).map((t) => ({ date: t.date, score: t.score, model: t.model_version }))

/** The brain's own line when it has one; else the daily check's line. `dailyTrail` is always the daily check's,
 *  so a page can still name what that (different) model says. */
export function pickTrail(brainTrail: TrailPoint[], dailyTrail: TrailPoint[]) {
  const trailSource: TrailSource = brainTrail.length > 0 ? 'brain' : 'daily'
  return { trail: trailSource === 'brain' ? brainTrail : dailyTrail, trailSource, dailyTrail }
}

/** The brain's own score per day for one stock. */
export function useBrainTrail(symbol: string) {
  return useRouteQuery('brain_score_trail', {
    queryKey: ['brain-score-trail', symbol],
    queryFn: () => api.brainScoreTrail(symbol),
    retry: false,
  })
}

/** Everything the two pages read for one stock, in one place (same query keys as the rest of the app). */
export function useStockData(decision: BrainDecision, run: BrainRun) {
  const symbol = decision.symbol
  const candles = useRouteQuery('candles', { queryKey: ['candles', symbol, 66], queryFn: () => api.candles(symbol, 66) })
  const trail = useRouteQuery('score_trail', {
    queryKey: ['stock-score-trail', symbol],
    queryFn: () => api.stockScoreTrail(symbol),
    retry: false,
  })
  const brainTrailQ = useBrainTrail(symbol)
  const brief = useStockBrief(symbol)
  const changes = useChanges(decision.kind === 'idea' ? run.run_id : undefined)

  // The current price is its own, separately timestamped read. The brain's decision stays frozen
  // to its run; only this number moves. Without a snapshot we fall back to the stored closes.
  const snap = useRouteQuery('market_snapshot', {
    queryKey: ['price-snapshot', symbol],
    queryFn: () => api.priceSnapshot(symbol),
    refetchInterval: 60_000,
    retry: false,
  })
  const snapshot = snap.data && snap.data.price != null ? snap.data : undefined

  const rows = candles.data ?? []
  const last = snapshot ? snapshot.price! : rows.at(-1)?.close
  const prev = snapshot ? (snapshot.prev_close ?? undefined) : rows.at(-2)?.close
  const change =
    snapshot ? (snapshot.change_pct != null && prev ? last! - prev : null) : last != null && prev ? last - prev : null
  const row = changes.data?.ideas.find((r) => r.symbol.toUpperCase() === symbol.toUpperCase())
  const idea: IdeaChange | null = row ? ideaChange(row) : null

  return {
    candleRows: rows,
    snapshot,
    last,
    prev,
    change,
    closeOn: snapshot ? undefined : rows.at(-1)?.ts,
    // The line next to the headline is the brain's OWN score per day (same model as the headline). Only when the
    // brain has no stored days yet does it fall back to the cap-tier daily check, and then says so.
    ...pickTrail(toTrail(brainTrailQ.data?.score_trail), toTrail(trail.data?.score_trail)),
    // The move and the trend are the server's, from the same line that is drawn (the brain's own when it has one).
    trend: (brainTrailQ.data?.score_trail?.length ? brainTrailQ.data?.trend : trail.data?.trend) ?? null,
    scoreChange: (brainTrailQ.data?.score_trail?.length ? brainTrailQ.data?.change : trail.data?.change) ?? null,
    brief: brief.data as StockBriefData | undefined,
    idea,
    changesNote: changes.data && !changes.data.comparable ? changes.data.note : null,
  }
}

/** The buy level the brain stored in its own words, as the server read it (0-100), or null: "not recorded". The setting
 *  of today never stands in for it, and nothing is read out of the reason text here. */
export function buyLevel(d: BrainDecision): number | null {
  const v = d.buy_level?.value
  return typeof v === 'number' && Number.isFinite(v) ? v : null
}

const WORD_SAY: Record<string, string> = {
  TRADE: 'Buy it, with the usual plan.',
  WATCH: 'Good idea. Keep an eye on it, not a buy today.',
  WAIT: 'Nothing to do today.',
  AVOID: 'Stay away for now.',
  HOLD: 'Keep it: the plan is working.',
  MONITOR: 'Keep it, but watch it closely.',
  REDUCE: 'Sell some.',
  EXIT: 'Sell it all.',
}

export const wordSay = (word: string): string => WORD_SAY[word] ?? word

/** #697: what a screen says for an idea. A TRADE the server does not call actionable never says "Buy it". */
export const wordSayFor = (d: BrainDecision, word: string): string =>
  d.kind === 'idea' && word === 'TRADE' && isExperiment(d)
    ? `${experimentNote(d).label}. ${experimentNote(d).reason}`
    : wordSay(word)
export const wordLabelFor = (d: BrainDecision, word: string): string =>
  d.kind === 'idea' && word === 'TRADE' && isExperiment(d) ? 'EXPERIMENT' : wordLabel(word)

export { shownWord }

/** Owner decision (ss11): no Buy on ideas the brain says WAIT or AVOID. */
export const brainAllowsBuy = (word: string): boolean => word !== 'AVOID' && word !== 'WAIT'

export function wordTone(word: string): 'green' | 'amber' | 'red' | 'grey' {
  const c = wordTagColor(word)
  return c === 'green' ? 'green' : c === 'amber' ? 'amber' : c === 'red' ? 'red' : 'grey'
}

const SHORT = ['Data', 'Market', 'Situation', 'Memory', 'Opinion', 'Safety check', 'Decide', 'Learn'] as const

type Pass = 'yes' | 'stop' | 'no' | 'na'

/** For each of the eight steps: passed, stopped here, or not reached / not recorded. */
export function stepPasses(d: BrainDecision, steps: BrainStep[], owner = true): Pass[] {
  const stop = stopOf(d, owner)
  const stopAt = stop?.step ?? 99
  return steps.map((s) => {
    if (s.n === stopAt) return 'stop'
    if (s.state === 'na' && s.n < stopAt) return 'na'
    if (s.n > stopAt) return 'no'
    return s.state === 'none' || s.state === 'later' ? 'no' : 'yes'
  })
}

// ---------------------------------------------------------------- header --

function initials(symbol: string): string {
  return symbol.replace(/[^A-Z]/g, '').slice(0, 3) || symbol.slice(0, 3)
}

export function StockMark({ symbol }: { symbol: string }) {
  return (
    <div className="sp-logo">
      <div className="sp-logo-mark">{initials(symbol)}</div>
    </div>
  )
}

/** The paper Buy: same practice-book buy as Opportunities, for this stock. */
export function BuyBox({ symbol, open, onClose }: { symbol: string; open: boolean; onClose: () => void }) {
  const queryClient = useQueryClient()
  const caps = useSymbolCaps()
  const [qty, setQty] = useState('1')
  const buy = useMutation({
    mutationFn: () =>
      api.testerPaperBuy({ symbol, quantity: Number(qty), cap_tier: caps.get(symbol.toUpperCase()) ?? 'large' }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['testerPositions'] })
      queryClient.invalidateQueries({ queryKey: ['testerSummary'] })
    },
  })
  if (!open) return null
  return (
    <form
      className="sp-buyform"
      data-testid="buy-form"
      onSubmit={(e) => {
        e.preventDefault()
        buy.mutate()
      }}
    >
      <b>Paper buy {symbol}</b>
      <input
        type="number"
        min={1}
        value={qty}
        onChange={(e) => setQty(e.target.value)}
        aria-label="Quantity"
      />
      <button className="sp-btn sp-btn-buy" type="submit" disabled={!Number(qty) || buy.isPending}>
        {buy.isPending ? 'Buying…' : 'Confirm buy'}
      </button>
      <button className="sp-btn" type="button" onClick={onClose}>
        Close
      </button>
      {buy.isSuccess && (
        <span className="sp-pos" style={{ fontWeight: 700 }}>
          Bought {buy.data.quantity} × {buy.data.symbol} at ₹{inr(buy.data.entry_price)} (practice money).
        </span>
      )}
      {buy.isError && <span className="sp-err">{(buy.error as Error).message}</span>}
    </form>
  )
}

export function StockHeader({
  decision: d,
  last,
  change,
  prev,
  cap,
  analysisTo,
  snapshot,
  closeOn,
  withBuy = true,
}: {
  decision: BrainDecision
  last?: number
  change: number | null
  prev?: number
  cap?: string
  analysisTo?: string
  snapshot?: PriceSnapshot
  /** The timestamp of the stored candle the fallback close comes from (so the page can say which day it is). */
  closeOn?: string
  withBuy?: boolean
}) {
  const [buying, setBuying] = useState(false)
  const up = (change ?? 0) >= 0
  const buyOk = brainAllowsBuy(finalWord(d)) && isActionable(d)
  // Buy is a paper order in the owner's test book: customers analyse here and trade with their own broker.
  const { canManage } = usePlan()
  const candlesOk = useRouteAccess('candles').allowed
  return (
    <>
      <div className="sp-head">
        <div className="sp-id">
          <StockMark symbol={d.symbol} />
          <div style={{ minWidth: 0 }}>
            <div className="sp-name">
              <h1 className="sp-sym">{d.symbol}</h1>
              {cap && <span className="sp-cap">{cap}</span>}
            </div>
            <div className="sp-tagline">
              {d.kind === 'holding' ? 'A stock the bot holds (paper)' : 'An idea from tonight’s run'}
            </div>
          </div>
        </div>
        <div className="sp-actions">
          {last == null && !snapshot && !candlesOk && <NotInPlan what="Price history" />}
          {last != null && (
            <div className="sp-price">
              <b>₹{inr(last)}</b>
              {change != null && prev ? (
                <span className={up ? 'sp-pos' : 'sp-neg'}>
                  {up ? '▲' : '▼'} ₹{inr(Math.abs(change))} ({Math.abs((change / prev) * 100).toFixed(2)}%)
                </span>
              ) : null}
              {/* Without a live snapshot the number is the stored close: say which day it is from, always. */}
              {!snapshot && (
                <span className="sp-small" data-testid="close-note">
                  {closeDateText(closeOn) ? `Last close on ${closeDateText(closeOn)}` : 'Last close'}
                </span>
              )}
              {snapshot && (
                <span
                  className={`sp-small${snapshot.state === 'stale' || snapshot.state === 'delayed' ? ' sp-neg' : ''}`}
                  data-testid="price-note"
                  data-state={snapshot.state}
                >
                  {snapshot.note}
                </span>
              )}
            </div>
          )}
          {withBuy && canManage && !buyOk && (
            <span className="sp-small" data-testid="no-buy-note" style={{ maxWidth: 190 }}>
              {brainAllowsBuy(finalWord(d)) && isExperiment(d) && d.recommendation?.status !== 'recommendation'
                ? `${experimentNote(d).label}. ${experimentNote(d).reason}`
                : `The brain says ${finalWord(d)}, so there is no Buy here.`}
            </span>
          )}
          {withBuy && canManage && buyOk && (
            <div className="sp-btnbox">
              <button className="sp-btn sp-btn-buy" type="button" onClick={() => setBuying((v) => !v)} data-testid="buy-button">
                Buy
              </button>
              <span className="sp-small" style={{ textAlign: 'center' }}>
                Paper buy · practice money
              </span>
            </div>
          )}
          {analysisTo && (
            <Link className="sp-btn" to={analysisTo}>
              Full analysis ›
            </Link>
          )}
        </div>
      </div>
      {withBuy && canManage && buyOk && <BuyBox symbol={d.symbol} open={buying} onClose={() => setBuying(false)} />}
      {!canManage && (
        <p className="sp-small" data-testid="research-note">
          AI research signal, not investment advice. The score is a ranking and past results are not a promise. You place any
          trade yourself, with your own broker.
        </p>
      )}
      {canManage && d.stock_verdict_restored && (
        <p className="sp-small" data-testid="two-answers">
          Decision: <b>{finalWord(d)}</b>. {ROOM_NOTE}
        </p>
      )}
    </>
  )
}

// ---------------------------------------------------------------- glance --

export function Glance({
  decision: d,
  run,
  trail,
  trend,
  idea,
  runAt,
}: {
  decision: BrainDecision
  run: BrainRun
  trail: TrailPoint[]
  /** The server's trend for the line (post-release item 2); absent on an older server. */
  trend?: ScoreTrend | null
  idea: IdeaChange | null
  runAt?: string
}) {
  const word = shownWord(d)
  const pts = scorePoints(decisionScore(d))
  const level = buyLevel(d)
  // The bars and the rising/easing mark come from the daily trail's latest single-model run. The big number is the
  // brain's and is never part of that line.
  const brain = scoreToday(d, run)
  const daily = latestRun(trail)
  const week = daily.slice(-5)
  const direction = trendDirection(trend)
  const scores = run.decisions.filter((x) => x.kind === 'idea').map((x) => decisionScore(x))
  const rank = d.kind === 'idea' ? scoreRank(decisionScore(d), scores) : null
  const moved = idea?.placesMoved ?? null
  const trailOk = useRouteAccess('score_trail').allowed

  return (
    <div className="sp-glance" data-testid="stock-glance">
      <div className="sp-card sp-stat">
        <div className="sp-label">5-day model score</div>
        <div className="sp-row">
          <span className="sp-big">{pts ?? '—'}</span>
          {pts != null && <span className="sp-small" style={{ fontSize: 14 }}>out of 100</span>}
          {direction !== 0 && (
            <span className={`sp-pill ${direction > 0 ? 'sp-pill-up' : 'sp-pill-down'}`} style={{ marginLeft: 'auto' }}>
              {direction > 0 ? '▲ rising' : '▼ easing'}
            </span>
          )}
        </div>
        {week.length >= 2 ? (
          <div className="sp-bars" aria-label="Strength score over the last days">
            {week.map((t) => (
              <i key={t.date} style={{ height: `${Math.max(6, scorePoints(t.score) ?? 0)}%` }} title={`${t.date}: ${scorePoints(t.score)}`} />
            ))}
          </div>
        ) : trailOk ? (
          <p className="sp-small">The day-by-day list starts with the next daily check.</p>
        ) : (
          <NotInPlan what="Score trail" />
        )}
        <div className="sp-between">
          <span>{week.length >= 2 ? `Last ${week.length} days` : ' '}</span>
          {d.kind === 'idea' && <span data-testid="buy-level">Buy level: {level ?? 'not recorded'}</span>}
        </div>
        <p className="sp-small" data-testid="glance-score-model">
          {brain ? `Big number: brain, ${modelLabel(brain.model)}.` : ''}
          {week.length >= 2 ? ` Bars: daily check, ${modelLabel(trailModel(trail))}.` : ''}
          {daily.length < trail.length && daily.length > 0 ? ' Earlier days used a different model and are left out.' : ''}
        </p>
      </div>

      <div className="sp-card sp-stat">
        <div className="sp-label">Rank today</div>
        <div className="sp-row">
          <span className="sp-big">{rank ? `#${rank.rank}` : '—'}</span>
          {rank && <span className="sp-small" style={{ fontSize: 14 }}>of {rank.of} stocks</span>}
        </div>
        {moved != null && moved !== 0 && (
          <span className={`sp-pill ${moved > 0 ? 'sp-pill-up' : 'sp-pill-down'}`}>
            {moved > 0 ? '▲' : '▼'} {Math.abs(moved)} {Math.abs(moved) === 1 ? 'place' : 'places'} since yesterday
          </span>
        )}
        <div className="sp-small">
          {idea?.rankBefore ? `Was ${ordinal(idea.rankBefore.rank)} yesterday. ` : ''}A ranking, not a chance of profit.
        </div>
      </div>

      <div className="sp-card sp-stat sp-word" data-tone={wordTone(word)}>
        <div className="sp-label">The brain says</div>
        <div className="sp-big">{wordLabelFor(d, word)}</div>
        <div className="sp-say">{wordSayFor(d, word)}</div>
        {runAt && <div className="sp-small">{runAt}</div>}
      </div>
    </div>
  )
}

// ------------------------------------------------------------ why no trade --

/** Why a stock the brain scored is not a TRADE, in one place: the reason, that a score is not permission,
 *  and when the brain looks again (only where the stored reason names a date). Nothing for a TRADE. */
export function WhyNoTrade({ decision: d }: { decision: BrainDecision }) {
  if (d.kind === 'idea' && isExperiment(d) && finalWord(d) === 'TRADE') {
    // #697: the Brain's word is TRADE but the server does not call the idea a recommendation.
    const n = experimentNote(d)
    return (
      <section className="sp-card sp-whynot" aria-label="Why no trade?" data-testid="why-no-trade">
        <h2 className="sp-h2">{n.label}</h2>
        <p className="sp-whynot-main">{n.reason}</p>
        <p className="sp-small">{SCORE_IS_NOT_PERMISSION}</p>
      </section>
    )
  }
  if (d.kind !== 'idea' || finalWord(d) === 'TRADE') return null
  const items = whyNotTrade(d).filter((i) => i.kind !== 'owner_overrule')
  const first = items[0]
  const review = nextReview(items)
  return (
    <section className="sp-card sp-whynot" aria-label="Why no trade?" data-testid="why-no-trade">
      <h2 className="sp-h2">Why no trade?</h2>
      <p className="sp-whynot-main">{first ? first.text : NOTHING_STORED}</p>
      <p className="sp-small">{SCORE_IS_NOT_PERMISSION}</p>
      {review && (
        <p className="sp-small" data-testid="next-review">
          <b>Next review:</b> {review}
        </p>
      )}
    </section>
  )
}

// ---------------------------------------------------------- score monitor --

const MONITOR_DAYS = 7

/** The brain's own score for this run, dated by the Indian calendar day the run belongs to. */
export function scoreToday(d: BrainDecision, run: BrainRun): TrailPoint | null {
  const score = decisionScore(d) // the same rule as the classic page: only a model score is a score
  if (score == null || !run.started_at) return null
  const date = new Date(run.started_at).toLocaleDateString('en-CA', { timeZone: 'Asia/Kolkata' })
  return { date, score, model: brainModelOf(d) }
}

/** The latest unbroken run of days that came from ONE known model, oldest first. Every trend (arrow, weekly change,
 *  bars) and any threshold line must be built from this and nothing longer: a line drawn across a model change
 *  shows the change of model as if it were the stock changing. A latest day with no recorded model has no
 *  comparable run (empty). The brain's own score is never part of this series. */
export function latestRun(trail: TrailPoint[]): TrailPoint[] {
  const key = modelKey(trail.at(-1)?.model)
  if (key == null) return []
  let start = trail.length - 1
  while (start > 0 && modelKey(trail[start - 1]!.model) === key) start--
  return trail.slice(start)
}

/** True when day `b` follows day `a` on the same known model, so a move between them means something. */
export function comparableDays(a: TrailPoint | undefined, b: TrailPoint): boolean {
  return a != null && sameModel(a.model, b.model)
}

/** "mid-size companies" for a cap-tier model name, in plain words. */
function sizeWords(m: string | null | undefined): string {
  const s = (m ?? '').toLowerCase()
  if (s.includes('smallcap')) return 'small companies'
  if (s.includes('midcap')) return 'mid-size companies'
  if (s.startsWith('swing_classifier')) return 'large companies'
  return 'a different group of stocks'
}

const dayMonth = (iso: string) =>
  new Date(`${iso}T00:00:00`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })

/** Whole calendar days between two ISO dates. */
function daysBetween(a: string, b: string): number {
  return Math.round((Date.parse(`${b}T00:00:00Z`) - Date.parse(`${a}T00:00:00Z`)) / 86_400_000)
}

/** The last few daily scores with their dates, so a falling or rising score is visible at a glance.
 *  Days the model did not run are left out, and a longer-than-a-weekend jump is marked, never filled in. */
export function ScoreMonitor({
  trail,
  level,
  today,
  source = 'daily',
  other,
}: {
  trail: TrailPoint[]
  level?: number | string | null
  today?: TrailPoint | null
  /** 'brain': the line IS the brain's own score per day, so its last day is the headline number. */
  source?: TrailSource
  /** The cap-tier daily check's latest day, named separately when it comes from a different model. */
  other?: TrailPoint | null
}) {
  // With source 'daily' the brain's score (`today`) is shown on its own below and is never a point on this line.
  const days = trail.slice(-MONITOR_DAYS)
  const brainLine = source === 'brain'
  const otherShown = other != null && !sameModel(other.model, trailModel(trail)) ? other : null
  const broken = days.some((t, i) => i > 0 && !comparableDays(days[i - 1], t))
  return (
    <section className="sp-card sp-monitor" aria-label="5-day model score, day by day" data-testid="score-monitor">
      <div className="sp-flow-head" style={{ marginBottom: 0 }}>
        <div>
          <h2 className="sp-h2">Is the score holding up?</h2>
          <div className="sp-sub">
            {brainLine
              ? `The brain’s score on each of the last days it ran (${modelLabel(trailModel(trail))}). The last one is the same number as the headline.`
              : `The 5-day model score on each of the last days the daily check ran (${modelLabel(trailModel(trail))}).`}
            {broken && ' Where the model changed, the line is broken and no move is counted across the break.'}
          </div>
        </div>
        {level != null && <span className="sp-pill sp-pill-amber">Buy level: {level}</span>}
      </div>
      {days.length === 0 ? (
        <p className="sp-small">No daily scores saved for this stock yet. The list starts with the next daily check.</p>
      ) : (
        <div className="sp-scroll">
          <ol className="sp-monitor-days">
            {days.map((t, i) => {
              const before = days[i - 1]
              // A move only means something between two days of the SAME KNOWN model.
              const same = comparableDays(before, t)
              const move = same ? scoreMove(before!.score, t.score) : null
              const gap = before ? daysBetween(before.date, t.date) > 3 : false
              return (
                <li
                  key={t.date}
                  data-testid="score-monitor-day"
                  data-model-break={before && !same ? 'true' : undefined}
                  className={i === days.length - 1 ? 'sp-monitor-now' : undefined}
                  style={before && !same ? { borderLeft: '2px dashed currentColor', paddingLeft: 8 } : undefined}
                  title={modelLabel(t.model)}
                >
                  <span className="sp-small">{dayMonth(t.date)}</span>
                  <strong>{scorePoints(t.score)}</strong>
                  {before && !same ? (
                    <span className="sp-small" data-testid="score-monitor-break">
                      model changed: {modelLabel(t.model)}
                    </span>
                  ) : move != null && move !== 0 ? (
                    <span className={move > 0 ? 'sp-pos' : 'sp-neg'}>
                      {move > 0 ? '▲' : '▼'} {Math.abs(move)}
                    </span>
                  ) : (
                    <span className="sp-small">{before ? 'same' : ' '}</span>
                  )}
                  {gap && <span className="sp-small">after a gap</span>}
                </li>
              )
            })}
          </ol>
        </div>
      )}
      {today && !brainLine && (
        <p className="sp-small" data-testid="score-monitor-brain">
          <b>Brain’s score today: {scorePoints(today.score)}</b> · 5-day model score · {modelLabel(today.model)}. It is
          shown on its own: it is not a point on the daily line above, and the two are not compared.
        </p>
      )}
      {brainLine && otherShown && (
        <p className="sp-small" data-testid="score-monitor-other">
          <b>Why another number can differ:</b> a second model, built for {sizeWords(otherShown.model)}, also checks this
          stock every day. It gave {scorePoints(otherShown.score)} on {dayMonth(otherShown.date)}. That is a different
          model, so its number is not the brain’s score. The brain’s decision uses only the brain’s score above.
        </p>
      )}
    </section>
  )
}

// ------------------------------------------------------------------ flow --

const TONE_ICON: Record<string, string> = { ok: '✓', warn: '!', bad: '✕', info: '•' }

/** The full reasoning for the chosen step: short bullets with a status icon each, and links to research further. */
function StepPanel({ d, run, n, index, stoppedHere }: { d: BrainDecision; run: BrainRun; n: number; index: number; stoppedHere: boolean }) {
  const detail = stepDetail(d, run, n)
  const changes = n === 7 ? safeChanges(d).slice(0, 4) : []
  return (
    <div className="sp-detail" data-testid="step-detail" data-stopped={stoppedHere}>
      <div className="sp-why-kicker">
        {stoppedHere ? 'Where it stopped · ' : ''}Step {index}, {SHORT[n - 1]}: what the brain looked at
      </div>
      <ul className="sp-bul">
        {detail.bullets.map((b, i) => (
          <li key={`${i}:${b.text}`} data-tone={b.tone}>
            <span className="sp-bul-i" aria-hidden="true">{TONE_ICON[b.tone]}</span>
            <span>{b.text}</span>
          </li>
        ))}
      </ul>
      {changes.length > 0 && (
        <div className="sp-detail-more">
          <b>What would change it</b>
          <ul>
            {changes.map((t) => (
              <li key={t}>{t}</li>
            ))}
          </ul>
        </div>
      )}
      {detail.links.length > 0 && (
        <div className="sp-detail-links">
          {detail.links.map((l) => (
            <Link key={l.to + l.label} to={l.to}>
              {l.label} ›
            </Link>
          ))}
        </div>
      )}
    </div>
  )
}

export function BrainFlow({
  decision: d,
  run,
  analysisTo,
  full = false,
  compact = false,
}: {
  decision: BrainDecision
  run: BrainRun
  analysisTo?: string
  full?: boolean
  /** The short stock page: the seven steps with a short tag each (OK, CAREFUL, ...), no sentences. */
  compact?: boolean
}) {
  // No account-money step in the chain for anyone: a customer knows what they can invest, and the owner's own
  // limits are a separate, later feature. Seven steps, display only.
  const steps = brainSteps(d, run, false)
  const pass = stepPasses(d, steps, false)
  const stop = stopOf(d, false)
  const passed = pass.filter((p) => p === 'yes').length
  const applicable = steps.length
  const stepCount = steps.length
  const lastIdx = pass.reduce((acc, p, i) => (p === 'yes' || p === 'stop' ? i : acc), 0)
  const changes = (d.what_would_change ?? []).filter((c) => c.text.trim() !== '')
  const [openStep, setOpenStep] = useState<number | null>(null)
  // Full analysis: click any step circle to read the full reasoning for it; the step that stopped the idea opens first.
  const [picked, setPicked] = useState<number | null>(null)
  const shownN = picked ?? stop?.step ?? steps[steps.length - 1]?.n ?? 7
  const shownIdx = Math.max(0, steps.findIndex((x) => x.n === shownN))

  return (
    <section className="sp-card" aria-label={`How the brain thought about ${d.symbol}`} data-testid="brain-steps">
      <div className="sp-flow-head">
        <div>
          <h2 className="sp-h2">{compact ? 'How the brain decided' : 'What does the brain say today, and why?'}</h2>
          <div className="sp-sub">
            {stop
              ? `${d.symbol} passed ${passed} of ${applicable} steps and stopped at step ${steps.findIndex((x) => x.n === stop.step) + 1}.`
              : `${d.symbol} passed ${passed} of ${applicable} steps.`}
          </div>
        </div>
        <div className="sp-legend">
          <span><span className="sp-dot" style={{ background: 'var(--sp-green)' }} />Passed</span>
          <span><span className="sp-dot" style={{ background: 'var(--sp-red)' }} />Stopped here</span>
          <span><span className="sp-dot" style={{ background: '#c3c7d8' }} />Not reached</span>
        </div>
        {analysisTo && !compact && (
          <Link className="sp-btn sp-btn-ai" to={analysisTo} data-testid="ai-analysis-button">
            ✦ AI analysis ›
          </Link>
        )}
      </div>
      <div className="sp-scroll">
        <ol className={`sp-flow${full ? ' sp-flow-full' : ''}${compact ? ' sp-flow-compact' : ''}`} style={{ ['--n' as string]: stepCount }}>
          <li className="sp-flow-done" style={{ width: `${(lastIdx * 100) / stepCount}%` }} aria-hidden="true" />
          {steps.map((s, i) => (
            <li key={s.n} className="sp-step" data-pass={pass[i]} data-state={s.state}>
              {full ? (
                <button
                  type="button"
                  className="sp-step-btn"
                  data-picked={shownN === s.n}
                  aria-pressed={shownN === s.n}
                  aria-label={`Step ${i + 1}, ${SHORT[s.n - 1]}: show the full reasoning`}
                  onClick={() => setPicked(s.n)}
                >
                  <span className="sp-step-n">{i + 1}</span>
                  <b className="sp-step-t">{SHORT[s.n - 1]}</b>
                </button>
              ) : (
                <>
                  <span className="sp-step-n">{i + 1}</span>
                  <b className="sp-step-t">{SHORT[s.n - 1]}</b>
                </>
              )}
              {compact ? null : full ? (
                <span className="sp-step-l">{withoutScorePercent(s.line)}</span>
              ) : (
                <button
                  type="button"
                  className="sp-step-l sp-step-tap"
                  data-open={openStep === s.n}
                  aria-expanded={openStep === s.n}
                  onClick={() => setOpenStep(openStep === s.n ? null : s.n)}
                >
                  {withoutScorePercent(s.line)}
                </button>
              )}
              <span className="sp-chip" data-state={s.state}>{s.tag}</span>
            </li>
          ))}
        </ol>
      </div>
      {full ? (
        <StepPanel d={d} run={run} n={shownN} index={shownIdx + 1} stoppedHere={stop?.step === shownN} />
      ) : null}
      {compact || full ? null : stop ? (
        <div className="sp-why" data-testid="why-stopped">
          <div className="sp-why-main">
            <div className="sp-why-kicker">Why it stopped · step {steps.findIndex((x) => x.n === stop.step) + 1}, {SHORT[stop.step - 1]}</div>
            <div className="sp-why-text">{withoutScorePercent(stop.why.text)}</div>
            {stop.why.detail && <p className="sp-small" style={{ marginTop: 6 }}>What the brain recorded: {withoutScorePercent(stop.why.detail)}</p>}
          </div>
          {changes.length > 0 && (
            <div className="sp-why-more">
              <b>What would change it</b>
              <ul>
                {changes.slice(0, full ? 6 : 3).map((c) => (
                  <li key={`${c.key}:${c.text}`}>{c.text}</li>
                ))}
              </ul>
            </div>
          )}
          {analysisTo && !full && (
            <Link to={analysisTo} style={{ fontWeight: 700, fontSize: 14, textDecoration: 'none', whiteSpace: 'nowrap' }}>
              See the details ›
            </Link>
          )}
        </div>
      ) : (
        <p className="sp-small" style={{ marginTop: 16 }}>
          Past cases are history, not a promise. {SCORE_HINT}
        </p>
      )}
    </section>
  )
}

/** "Room left to invest" against the smallest buy, from today's limits (not the 15:50 run's), so it says "right now". */
export function MoneyMeter() {
  const limits = useQuery({ queryKey: ['riskLimits'], queryFn: api.riskLimits, retry: false })
  const l = limits.data
  if (!l || !l.min_position_inr) return null
  const room = Math.max(0, l.room_inr)
  const need = l.min_position_inr
  const short = Math.max(0, need - room)
  const pct = Math.min(100, Math.round((room / need) * 100))
  return (
    <div className="sp-money" data-testid="money-meter">
      <div className="sp-between">
        <span>Room left to invest, right now</span>
        <span>smallest buy needs ₹{inr(need, 0)}</span>
      </div>
      <div className="sp-meter" role="img" aria-label={`₹${inr(room, 0)} free of ₹${inr(need, 0)} needed`}>
        <i style={{ width: `${pct}%` }} />
      </div>
      <div className="sp-between">
        <span><b>₹{inr(room, 0)}</b> free</span>
        {short > 0 ? <b className="sp-neg">₹{inr(short, 0)} short</b> : <b className="sp-pos">Enough room now</b>}
      </div>
      <p className="sp-small">
        Today’s limits (₹{inr(l.invested_inr, 0)} of ₹{inr(l.deployable_ceiling_inr, 0)} allowed is already invested). The brain’s 15:50 run may have seen different numbers.
      </p>
    </div>
  )
}

/** Step 6 in plain words (full-analysis page): the four money figures behind "no room", from today's limits. */
export function SafetyInWords({ decision: d }: { decision: BrainDecision }) {
  const { canManage } = usePlan()
  const limits = useQuery({ queryKey: ['riskLimits'], queryFn: api.riskLimits, retry: false, enabled: canManage })
  const l = limits.data
  if (!canManage || stopOf(d)?.why.kind !== 'risk_no_room' || !l) return null
  const pct = Math.round(l.deployable_fraction * 100)
  const figures: [string, number, boolean][] = [
    ['Allowed to invest', l.deployable_ceiling_inr, false],
    ['Already invested', l.invested_inr, false],
    ['Room left', Math.max(0, l.room_inr), l.room_inr < l.min_position_inr],
    ['Smallest buy', l.min_position_inr, false],
  ]
  return (
    <section className="sp-card sp-stack" aria-label="Step 6 in plain words" data-testid="safety-in-words">
      <h2 className="sp-h2">Step 6 in plain words</h2>
      <p className="sp-bigtext" style={{ fontSize: 17 }}>
        {l.plain_regime ? `${l.plain_regime}: ` : ''}only {pct}% of your money may be invested right now.
      </p>
      <div className="sp-figs">
        {figures.map(([k, v, bad]) => (
          <div key={k} className="sp-card sp-card-flat">
            <span className="sp-small">{k}</span>
            <b className={bad ? 'sp-neg' : undefined} style={{ fontSize: 20 }}>₹{inr(v, 0)}</b>
          </div>
        ))}
      </div>
      <p className="sp-small">Today’s limits, not the 15:50 run’s. They change when the account or the market changes.</p>
    </section>
  )
}

// ----------------------------------------------------------------- plan ---

export function PlanLadder({ decision: d }: { decision: BrainDecision }) {
  if (d.kind !== 'idea' || d.entry_low == null || d.target == null || d.stop == null) return null
  const low = d.entry_low
  const high = d.entry_high ?? d.entry_low
  const mid = (low + high) / 2
  const half = halfOutPrice(mid)
  const word = finalWord(d)
  const buy = word === 'TRADE' && isActionable(d)
  const pad = (d.target - d.stop) * 0.04
  const lo = d.stop - pad
  const hi = d.target + pad
  const at = (p: number) => `${(((p - lo) / (hi - lo)) * 100).toFixed(1)}%`
  const stopPct = ((d.stop / mid - 1) * 100).toFixed(0)
  const targetPct = ((d.target / mid - 1) * 100).toFixed(0)

  return (
    <section
      className={`sp-card${buy ? '' : ' sp-illustrative'}`}
      aria-label="The plan"
      data-testid="plan-ladder"
      data-illustrative={buy ? undefined : 'true'}
      style={{ flex: '2 1 600px', display: 'flex', flexDirection: 'column', gap: 14 }}
    >
      <div className="sp-flow-head" style={{ marginBottom: 0 }}>
        <div>
          <h2 className="sp-h2">What is the plan?</h2>
          <div className="sp-sub">
            {buy
              ? 'The plan for this buy. Plan levels, not a forecast.'
              : 'Illustrative only: this is not a recommendation to buy. These are plan levels, not a forecast.'}
          </div>
        </div>
        <span className="sp-pill sp-pill-amber">Sold within {d.horizon_days} trading days</span>
      </div>
      <div className="sp-scroll">
        <div className="sp-ladder">
          <div className="sp-ladder-track" />
          <div className="sp-ladder-zone" style={{ left: at(low), width: `max(8px, calc(${at(high)} - ${at(low)}))` }} />
          <div className="sp-ladder-tick" style={{ left: at(d.stop), background: 'var(--sp-red)' }} />
          <div className="sp-ladder-tick" style={{ left: at(half), background: 'var(--sp-green)' }} />
          <div className="sp-ladder-tick" style={{ left: at(d.target), background: 'var(--sp-green-ink)' }} />
          <div className="sp-ladder-label" style={{ left: at(d.stop), top: 68 }}>
            <span className="sp-neg">Plan stop</span><b>₹{inr(d.stop)}</b><small>{stopPct}% · get out</small>
          </div>
          <div className="sp-ladder-label" style={{ left: `calc((${at(low)} + ${at(high)}) / 2)`, top: 0, width: 150 }}>
            <span style={{ color: 'var(--sp-blue-ink)' }}>{buy || isActionable(d) ? 'Buy zone' : 'Plan zone'}</span>
            <b>₹{inr(low, 0)}{high !== low ? ` – ₹${inr(high, 0)}` : ''}</b>
          </div>
          <div className="sp-ladder-label" style={{ left: at(half), top: 68 }}>
            <span className="sp-pos">Sell half</span><b>₹{inr(half)}</b><small>{halfText()} · lock in</small>
          </div>
          <div className="sp-ladder-label" style={{ left: at(d.target), top: 68, transform: 'translateX(-72%)' }}>
            <span className="sp-pos">Plan target</span><b>₹{inr(d.target)}</b><small>+{targetPct}% plan · sell rest</small>
          </div>
        </div>
      </div>
    </section>
  )
}

// -------------------------------------------------------------- company ---

export function CompanyCard({ brief, full = false }: { brief?: StockBriefData; full?: boolean }) {
  const c = brief?.q1_company
  return (
    <section className="sp-card" aria-label="What is this company?" data-testid="company-card" style={{ flex: '1 1 320px', display: 'flex', flexDirection: 'column', gap: 12 }}>
      <h2 className="sp-h2">What is this company?</h2>
      {!brief && <p className="sp-small">Loading…</p>}
      {c && (
        <>
          <p style={{ fontSize: full ? 16 : 15, lineHeight: 1.55, fontWeight: 500 }}>{c.answer}</p>
          {!c.available && c.why && <p className="sp-small">{c.why}</p>}
          <div className="sp-tags">
            {c.size && <span className="sp-tag sp-tag-violet">{c.size}</span>}
            {c.sector && <span className="sp-tag sp-tag-blue">{c.sector}</span>}
            {c.name && <span className="sp-tag">{c.name}</span>}
          </div>
        </>
      )}
    </section>
  )
}

// ---------------------------------------------------------- quick answers -

const rupees = (n: number | null | undefined) => (n == null ? null : `₹${inr(Math.abs(n), 0)}`)

export function moneyLine(brief?: StockBriefData): string {
  const m = brief?.q4_money
  if (!m) return 'Loading…'
  if (!m.available) return m.answer || 'Not available yet.'
  const loss = rupees(m.loss_if_stop)
  const gain = rupees(m.gain_if_target)
  return loss && gain ? `If the plan stop is reached, about ${loss} lost. If the plan target is reached, about ${gain} (plan arithmetic, not a forecast).` : m.answer
}

export function eventLine(brief?: StockBriefData): string {
  const e = brief?.q5_events
  if (!e) return 'Loading…'
  const first = e.events?.[0]
  return first ? first.plain : e.available ? NO_EVENTS : e.answer
}

export function evidenceLine(brief?: StockBriefData): string {
  return brief ? brief.q6_evidence.answer : 'Loading…'
}

export function QuickAnswers({ brief }: { brief?: StockBriefData }) {
  const items = [
    { icon: '₹', bg: 'var(--sp-green-bg)', fg: 'var(--sp-green-ink)', label: 'Money at stake', text: moneyLine(brief) },
    { icon: '◷', bg: 'var(--sp-blue-bg)', fg: 'var(--sp-blue-ink)', label: 'Coming up', text: eventLine(brief) },
    { icon: '↺', bg: 'var(--sp-amber-bg)', fg: 'var(--sp-amber-ink)', label: 'Worked before?', text: evidenceLine(brief) },
  ]
  return (
    <div className="sp-quick" data-testid="quick-answers">
      {items.map((it) => (
        <div key={it.label} className="sp-card sp-card-flat sp-q">
          <div className="sp-q-icon" style={{ background: it.bg, color: it.fg }}>{it.icon}</div>
          <div>
            <div className="sp-label" style={{ fontSize: 12 }}>{it.label}</div>
            <div className="sp-q-text">{it.text}</div>
          </div>
        </div>
      ))}
    </div>
  )
}

export function FullCta({ to }: { to: string }) {
  return (
    <Link className="sp-cta" to={to} data-testid="full-analysis-cta">
      <span>
        <b>Want the full story?</b>
        <span>The step-by-step details, the score day by day, what the AI sees, and more.</span>
      </span>
      <span className="sp-cta-btn">Open full analysis ›</span>
    </Link>
  )
}

// ------------------------------------------------- Today: figures + peek --

/** The server's trend in words ("up 3 days in a row", "down 2 points over 5 days"), or null when it has none. */
export function trendWords(trend: ScoreTrend | null | undefined): string | null {
  if (!trend || trend.kind == null) return null
  if (trend.kind === 'up_days' && trend.days != null) return `▲ up ${trend.days} days in a row`
  if (trend.kind === 'delta_up' && trend.points != null && trend.days != null) return `▲ up ${trend.points} points over ${trend.days} days`
  if (trend.kind === 'delta_down' && trend.points != null && trend.days != null) return `▼ down ${Math.abs(trend.points)} points over ${trend.days} days`
  if (trend.kind === 'steady') return 'steady over the last days'
  return null
}

/** Which way the score is moving, from the server's trend: 1 up, -1 down, 0 otherwise (steady, none, older server). */
export function trendDirection(trend: ScoreTrend | null | undefined): 1 | -1 | 0 {
  if (!trend) return 0
  if (trend.kind === 'up_days' || trend.kind === 'delta_up') return 1
  if (trend.kind === 'delta_down') return -1
  return 0
}

/** Score (with its last-5-days bars) and price for one idea row, so a row says more than name and rank. */
export function IdeaFigures({ d }: { d: BrainDecision }) {
  const candles = useRouteQuery('candles', { queryKey: ['candles', d.symbol, 66], queryFn: () => api.candles(d.symbol, 66) })
  const brainTrailQ = useBrainTrail(d.symbol)
  const rows = candles.data ?? []
  const last = rows.at(-1)?.close
  const prev = rows.at(-2)?.close
  const pct = last != null && prev ? ((last - prev) / prev) * 100 : null
  // Daily candles are stamped IST midnight (18:30 UTC the day before): read the date in India, not UTC.
  const lastTs = rows.at(-1)?.ts
  const closeDay = lastTs ? dayLabel(new Date(lastTs).toLocaleDateString('en-CA', { timeZone: 'Asia/Kolkata' })) : null
  // The number is the BRAIN's, and so are the arrow and bars: the brain's own score per day, same model, never
  // across a model change. (The cap-tier daily check is a different model and is not used here.)
  const fullTrail = toTrail(brainTrailQ.data?.score_trail)
  const week = latestRun(fullTrail).slice(-5)
  const dailyModel = modelLabel(trailModel(fullTrail))
  const pts = scorePoints(decisionScore(d))
  const direction = trendDirection(brainTrailQ.data?.trend)
  const trendLine = trendWords(brainTrailQ.data?.trend)
  return (
    <span className="spf" data-testid="idea-figures">
      <span className="spf-col">
        <span className="spf-k" title={`5-day model score · brain · ${modelLabel(brainModelOf(d))}`}>SCORE</span>
        <span className="spf-v">
          {pts ?? '—'}
          {direction !== 0 && (
            <span className={`spf-d ${direction > 0 ? 'sp-pos' : 'sp-neg'}`} title={`Brain’s score, ${dailyModel}: ${trendLine ?? ''}`}>
              {direction > 0 ? '▲' : '▼'}
            </span>
          )}
        </span>
        {week.length >= 2 && (
          <span className="spf-bars" aria-hidden="true" title={`Brain’s score, ${dailyModel}`}>
            {week.map((t, i) => (
              <i key={t.date} style={{ background: i === 0 || t.score >= week[i - 1]!.score ? '#1f9d6b' : '#d93a49' }} />
            ))}
          </span>
        )}
      </span>
      <span className="spf-col">
        <span className="spf-k" title="The stock's last closing price, not a live price">
          {closeDay ? `CLOSE · ${closeDay}` : 'LAST CLOSE'}
        </span>
        <span className="spf-v">{last != null ? `₹${inr(last)}` : '—'}</span>
        {pct != null && (
          <span className={`spf-s ${pct >= 0 ? 'sp-pos' : 'sp-neg'}`} title="Change on that day, not today">
            {pct >= 0 ? '▲' : '▼'} {Math.abs(pct).toFixed(2)}%
          </span>
        )}
      </span>
    </span>
  )
}

const CAP_NAME: Record<string, string> = { large: 'LARGE', midcap: 'MID', smallcap: 'SMALL' }

/** The quick look at one idea: the main figures without leaving Today, with Buy and a way into the full analysis. */
export function PeekCard({ decision: d, run, reason }: { decision: BrainDecision; run: BrainRun; reason: string }) {
  const caps = useSymbolCaps()
  const data = useStockData(d, run)
  const [buying, setBuying] = useState(false)
  const { canManage } = usePlan()
  const word = finalWord(d)
  const pts = scorePoints(decisionScore(d))
  const scores = run.decisions.filter((x) => x.kind === 'idea').map((x) => decisionScore(x))
  const rank = d.kind === 'idea' ? scoreRank(decisionScore(d), scores) : null
  const moved = data.idea?.placesMoved ?? null
  const pct = data.change != null && data.prev ? (data.change / data.prev) * 100 : null
  // The trend is the latest single-model run of the line beside the headline (the brain's own when it has one).
  const trend = trendWords(data.trend)
  const trendTitle = `${data.trailSource === 'brain' ? 'Brain’s score' : 'Daily check'}, ${modelLabel(trailModel(data.trail))}`
  const cap = caps.get(d.symbol.toUpperCase())
  const to = `/trademind/stock/${encodeURIComponent(d.symbol)}/analysis`
  const tone = isExperimentTrade(d) ? 'amber' : wordTone(word)

  return (
    <aside className="sp spf-peek" aria-label={`Quick look at ${d.symbol}`} data-testid="idea-peek">
      <div className="sp-id">
        <StockMark symbol={d.symbol} />
        <div style={{ flex: 1, minWidth: 0 }}>
          <div className="sp-name">
            <b style={{ fontSize: 18 }}>{d.symbol}</b>
            {cap && <span className="sp-cap">{CAP_NAME[cap]}</span>}
          </div>
          <div className="sp-small">{d.kind === 'holding' ? 'A stock the bot holds' : 'An idea from tonight’s run'}</div>
        </div>
        <span className="sp-chip" data-state={tone === 'green' ? 'ok' : tone === 'red' ? 'stop' : 'warn'}>
          {wordLabelFor(d, word)}
        </span>
      </div>
      <div className="spf-tiles">
        <div>
          <span className="sp-label" title={`5-day model score · ${modelLabel(brainModelOf(d))}`}>
            Score
          </span>
          <b>{pts ?? '—'}</b>
          {trend && (
            <small title={trendTitle} className={trend.startsWith('▼') ? 'sp-neg' : trend.startsWith('▲') ? 'sp-pos' : ''}>
              {trend}
            </small>
          )}
        </div>
        <div>
          <span className="sp-label">Rank</span>
          <b>{rank ? `#${rank.rank}` : '—'}</b>
          {moved != null && moved !== 0 && (
            <small className={moved > 0 ? 'sp-pos' : 'sp-neg'}>
              {moved > 0 ? '▲' : '▼'} {Math.abs(moved)} places
            </small>
          )}
        </div>
        <div>
          <span className="sp-label">Price</span>
          <b>{data.last != null ? `₹${inr(data.last)}` : '—'}</b>
          {pct != null && (
            <small className={pct >= 0 ? 'sp-pos' : 'sp-neg'}>
              {pct >= 0 ? '▲' : '▼'} {Math.abs(pct).toFixed(2)}%
            </small>
          )}
        </div>
        <div>
          <span className="sp-label">{isActionable(d) ? 'Buy zone' : 'Plan zone'}</span>
          <b style={{ fontSize: 14 }}>
            {d.entry_low != null
              ? `₹${inr(d.entry_low, 0)}${d.entry_high != null && d.entry_high !== d.entry_low ? ` – ₹${inr(d.entry_high, 0)}` : ''}`
              : '—'}
          </b>
          {d.stop != null && <small>Stop ₹{inr(d.stop, 0)}</small>}
        </div>
      </div>
      <p className="spf-reason">{reason}</p>
      <div className="spf-btns">
        <Link className="sp-btn sp-btn-ai" to={to}>
          Full analysis ›
        </Link>
        {canManage && brainAllowsBuy(word) && isActionable(d) && (
          <button className="sp-btn sp-btn-buy" type="button" onClick={() => setBuying((v) => !v)}>
            Buy
          </button>
        )}
      </div>
      {canManage && brainAllowsBuy(word) && isActionable(d) && <BuyBox symbol={d.symbol} open={buying} onClose={() => setBuying(false)} />}
    </aside>
  )
}
