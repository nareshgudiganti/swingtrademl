// The new look's full-analysis page for one stock: opened from the stock page's "Full analysis" and "AI analysis"
// buttons. The same eight steps with every line in full, the score day by day, what the AI sees, the three
// full answers (money, coming up, worked before), the company, what changed since yesterday and the price chart.
// The owner also has the stock's research history, which opens even when the stock is not in today's run.
// Display only: reads the brain's latest run and stored data.

import { Link, Navigate, useParams, useSearchParams } from 'react-router-dom'

import type { BrainDecision, BrainRun } from '../../api/types'
import { usePlan } from '../../lib/plan'
import { formatDateTime } from '../../lib/format'
import type { StockBriefData } from '../beginner/types'
import { NO_EVENTS } from '../beginner/UpcomingEvents'
import { changeHeadline, rankLine } from '../changes'
import { useSymbolCaps } from '../cap'
import { ROOM_NOTE, stockSituations, useLatestRun } from '../live'
import { barsFrom } from '../live-stock'
import { decisionScore, scorePoints, SCORE_HINT } from '../scoreText'
import { BrainGate, Candles, inr } from '../ui'
import {
  BrainFlow,
  buyLevel,
  CompanyCard,
  latestRun,
  modelLabel,
  PlanLadder,
  QuickAnswers,
  ScoreMonitor,
  scoreToday,
  shownWord,
  StockHeader,
  stepPasses,
  trailModel,
  useStockData,
  WhyNoTrade,
  wordSay,
  wordLabelFor, wordSayFor,
  wordTone,
  type TrailPoint,
  type TrailSource,
} from '../stockParts'
import { brainSteps, stopOf } from '../brainSteps'
import { isActionable, isExperimentTrade } from '../recommendation'
import { CompanyTab } from '../CompanyTab'
import { CaseAnalysis, ModelEvidence } from '../CaseAnalysis'
import { StockResearchHistory } from '../StockResearchHistory'
import { CAP_LABEL } from './StockNew'
import { Overrule } from './StockDetail'

export default function StockAnalysis({ owner = false }: { owner?: boolean }) {
  return (
    <BrainGate>
      <StockAnalysisBody owner={owner} />
    </BrainGate>
  )
}

function StockAnalysisBody({ owner }: { owner: boolean }) {
  const [params] = useSearchParams()
  const symbol = (useParams().symbol ?? '').toUpperCase()
  const run = useLatestRun().data!
  const decision = run.decisions.find((d) => d.symbol.toUpperCase() === symbol)
  if (decision) return <StockAnalysisView decision={decision} run={run} owner={owner} />
  if (!owner || params.get('tab') !== 'history') return <Navigate to={`/trademind/stock/${encodeURIComponent(symbol)}`} replace />
  return (
    <div className="tm-page sp" data-page="stock-analysis">
      <Link to={`/trademind/stock/${encodeURIComponent(symbol)}`} className="sp-back">
        ‹ Back to {symbol}
      </Link>
      <h2 className="sp-h2">{symbol} · Research history</h2>
      <p>{symbol} is not in the brain’s latest run, so there is no decision to show for it. What was saved earlier is below.</p>
      <StockResearchHistory symbol={symbol} />
    </div>
  )
}

function StockAnalysisView({ decision: d, run, owner }: { decision: BrainDecision; run: BrainRun; owner: boolean }) {
  const caps = useSymbolCaps()
  const { canManage } = usePlan()
  const data = useStockData(d, run)
  const [params, setParams] = useSearchParams()
  const asked = params.get('tab')
  // A tab typed into the address by someone who may not see it falls back to the decision.
  const tab = asked === 'company' ? 'company' : owner && asked === 'history' ? 'history' : 'brain'
  const word = shownWord(d)
  const back = `/trademind/stock/${encodeURIComponent(d.symbol)}`
  const cap = caps.get(d.symbol.toUpperCase())
  const steps = brainSteps(d, run, false)
  const passes = stepPasses(d, steps, false)
  const passed = passes.filter((p) => p === 'yes').length
  const applicable = steps.length
  const stop = stopOf(d, false)
  const answer = stop
    ? `Not a BUY today. ${d.symbol} passed ${passed} of ${applicable} steps and stopped at step ${steps.findIndex((x) => x.n === stop.step) + 1}.`
    : word === 'TRADE' && isActionable(d)
      ? `Every check passed. ${wordSay(word)}`
      : wordSayFor(d, word)
  const bars = barsFrom(data.candleRows)

  return (
    <div className="tm-page sp" data-page="stock-analysis">
      <div className="sp-flow-head" style={{ marginBottom: 0 }}>
        <Link to={back} className="sp-back">
          ‹ Back to {d.symbol}
        </Link>
        <span className="sp-label">Full analysis</span>
      </div>
      <StockHeader
        decision={d}
        last={data.last}
        prev={data.prev}
        change={data.change}
        snapshot={data.snapshot}
        closeOn={data.closeOn}
        cap={cap ? CAP_LABEL[cap] : undefined}
      />

      <div className="sp-tabs" role="tablist" aria-label="Full analysis sections">
        {([
          ['brain', 'Brain’s decision'],
          ['company', 'Company and news'],
          ...(owner ? [['history', 'Research history']] : []),
        ] as [string, string][]).map(([id, label]) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={tab === id}
            data-testid={`tab-${id}`}
            className="sp-tab"
            onClick={() => setParams(id === 'brain' ? {} : { tab: id }, { replace: true })}
          >
            {label}
          </button>
        ))}
      </div>

      {tab === 'history' ? (
        <StockResearchHistory symbol={d.symbol.toUpperCase()} securityId={d.security_id} />
      ) : tab === 'company' ? (
        <CompanyTab symbol={d.symbol} />
      ) : (
        <>
      <section className="sp-answer" data-tone={isExperimentTrade(d) ? 'amber' : wordTone(word)} data-testid="analysis-answer">
        <div className="sp-row" style={{ gap: 16, flexWrap: 'wrap' }}>
          <span className="sp-answer-word">{wordLabelFor(d, word)}</span>
          <span className="sp-answer-text">{answer}</span>
        </div>
        {canManage && d.stock_verdict_restored && !d.overruled_word && (
          <span className="sp-small" data-testid="room-note">
            {ROOM_NOTE} It did not buy.
          </span>
        )}
        <span className="sp-small">Brain’s run on {formatDateTime(run.started_at)}</span>
      </section>

      <BrainFlow decision={d} run={run} full />
      <WhyNoTrade decision={d} />
      <ScoreMonitor
        trail={data.trail}
        today={scoreToday(d, run)}
        source={data.trailSource}
        other={data.dailyTrail.at(-1) ?? null}
      />

      <CaseAnalysis decision={d} run={run} brief={data.brief} />
      <ModelEvidence decision={d} />

      <div className="sp-split">
        <ScoreChart trail={data.trail} source={data.trailSource} />
        <WhatAISees decision={d} run={run} />
      </div>

      <QuickAnswers brief={data.brief} />
      <Stories brief={data.brief} />

      <div className="sp-split">
        <PlanLadder decision={d} />
        <CompanyCard brief={data.brief} full />
      </div>

      <section className="sp-card sp-stack" aria-label="What changed since yesterday" data-testid="what-changed">
        <div>
          <h2 className="sp-h2">What changed since yesterday?</h2>
          <div className="sp-sub">Compared with the brain’s previous nightly run.</div>
        </div>
        {data.idea ? (
          <>
            <p className="sp-bigtext" style={{ fontSize: 17 }}>{changeHeadline(data.idea)}</p>
            {rankLine(data.idea) && <p>{rankLine(data.idea)}</p>}
          </>
        ) : (
          <p className="sp-small">{data.changesNote ?? 'There is no earlier nightly run to compare with yet.'}</p>
        )}
        <p className="sp-small">The ranking compares stocks with each other on the same day. It is not a chance of profit.</p>
      </section>

      {bars.length > 0 && (
        <section className="sp-card sp-stack" aria-label="Price chart">
          <h2 className="sp-h2">{d.symbol} · daily price</h2>
          <Candles bars={bars} height={300} target={d.target ?? undefined} stop={d.stop ?? undefined} />
        </section>
      )}

      {canManage && (
        <section className="sp-card sp-stack" aria-label="Change the decision">
          <h2 className="sp-h2">Disagree with the brain?</h2>
          <Overrule decision={d} />
        </section>
      )}
        </>
      )}
    </div>
  )
}

// ------------------------------------------------------------- score chart

export function ScoreChart({ trail, source = 'daily' }: { trail: TrailPoint[]; source?: TrailSource }) {
  // Only the latest unbroken run of one known model is drawn. The brain's buy level belongs to the brain's score,
  // not to this model, so it is deliberately not drawn here.
  const run = latestRun(trail)
  const days = run.slice(-12)
  const cut = run.length < trail.length ? trail[trail.length - run.length - 1] : undefined
  return (
    <section className="sp-card sp-stack" style={{ flex: '1 1 560px' }} aria-label="5-day model score, day by day" data-testid="score-chart">
      <div>
        <h2 className="sp-h2">5-day model score, day by day</h2>
        <div className="sp-sub" data-testid="score-chart-model">
          {source === 'brain'
            ? 'The brain’s score for this stock each day.'
            : 'How strongly the daily check’s model liked this stock each day.'}{' '}
          Model: {modelLabel(trailModel(trail))}.
          {cut && ` Days up to ${cut.date} came from a different model and are left out.`}
        </div>
      </div>
      {days.length < 2 ? (
        <p className="sp-small">Not enough daily scores from one model yet. The line starts with the next daily checks.</p>
      ) : (
        <>
          <div className="sp-chart">
            {days.map((t, i) => (
              <i key={t.date} style={{ height: `${Math.max(3, scorePoints(t.score) ?? 0)}%` }} title={`${t.date}: ${scorePoints(t.score)}`}>
                {i === days.length - 1 && <em>{scorePoints(t.score)}</em>}
              </i>
            ))}
          </div>
          <div className="sp-between">
            <span>{days.length} days ago</span>
            <span>Today</span>
          </div>
        </>
      )}
    </section>
  )
}

// ----------------------------------------------------------- what AI sees

export function WhatAISees({ decision: d, run }: { decision: BrainDecision; run: BrainRun }) {
  const sit = stockSituations(run, d.symbol).find((s) => s.label && s.label !== 'unlabelled')
  const pts = scorePoints(decisionScore(d))
  const level = buyLevel(d)
  const tr = d.honest_score?.track_record
  const hasRecord = !!(tr?.enough_evidence && tr.n != null && tr.hit_rate != null)
  const hits = hasRecord ? Math.round((tr!.hit_rate ?? 0) * (tr!.n ?? 0)) : 0
  const dial = (pct: number, color: string) => `conic-gradient(${color} 0 ${pct}%, #e4e6f0 ${pct}% 100%)`
  return (
    <section className="sp-card sp-stack" style={{ flex: '1 1 440px' }} aria-label={`What the AI sees in ${d.symbol}`} data-testid="what-ai-sees">
      <h2 className="sp-h2">What the AI sees in {d.symbol}</h2>
      <div className="sp-sees">
        <div className="sp-sees-icon">↔</div>
        <div>
          <div style={{ fontWeight: 700, fontSize: 15 }}>
            {sit ? `Situation: ${sit.label}${sit.is_unknown ? ' (never seen before)' : ''}` : 'No special situation named'}
          </div>
          <div className="sp-small" style={{ fontSize: 13 }}>
            {sit?.evidence[0] ?? 'The brain did not name a special situation for this stock.'}
          </div>
        </div>
      </div>
      <div className="sp-rings">
        <div className="sp-ring">
          <div className="sp-ring-dial" style={{ background: dial(pts ?? 0, '#3f55d6') }}>
            <b>{pts ?? '—'}</b>
          </div>
          <div style={{ fontSize: 13, fontWeight: 700 }}>Model score</div>
          <div className="sp-small">Out of 100</div>
        </div>
        <div className="sp-ring">
          {level != null ? (
            <div className="sp-ring-dial" style={{ background: dial(level, '#e0a72b') }}>
              <b>{level}</b>
            </div>
          ) : (
            <div className="sp-ring-dial sp-ring-empty">–</div>
          )}
          <div style={{ fontSize: 13, fontWeight: 700 }}>Buy level</div>
          <div className="sp-small">Score needed to buy</div>
        </div>
        <div className="sp-ring">
          {hasRecord ? (
            <div className="sp-ring-dial" style={{ background: dial(Math.round((tr!.hit_rate ?? 0) * 100), '#1f9d6b') }}>
              <b>{hits}/{tr!.n}</b>
            </div>
          ) : (
            <div className="sp-ring-dial sp-ring-empty">?</div>
          )}
          <div style={{ fontSize: 13, fontWeight: 700 }}>Past record</div>
          <div className="sp-small">
            {hasRecord ? `${hits} of ${tr!.n} similar cases reached the target` : 'No similar cases yet'}
          </div>
        </div>
      </div>
      {hasRecord && d.honest_score?.research_note && <p className="sp-small">Past record: {d.honest_score.research_note}</p>}
      <p className="sp-small">{SCORE_HINT}</p>
    </section>
  )
}

// ----------------------------------------------------------- story cards

function Stories({ brief }: { brief?: StockBriefData }) {
  const m = brief?.q4_money
  const loss = m?.available ? Math.abs(m.loss_if_stop ?? 0) : 0
  const gain = m?.available ? Math.abs(m.gain_if_target ?? 0) : 0
  const top = Math.max(loss, gain, 1)
  const events = brief?.q5_events.events ?? []
  const ev = brief?.q6_evidence

  return (
    <div className="sp-grid3" data-testid="story-cards">
      <section className="sp-card sp-stack" aria-label="How much money is at stake?">
        <h3 className="sp-h3">How much money is at stake?</h3>
        {!brief && <p className="sp-small">Loading…</p>}
        {m && !m.available && (
          <>
            <p className="sp-bigtext">{m.answer}</p>
            {m.why && <p className="sp-small">{m.why}</p>}
          </>
        )}
        {m?.available && (
          <>
            <p className="sp-bigtext">
              If the plan stop is reached, about ₹{inr(loss, 0)} lost. If the plan target is reached, about ₹{inr(gain, 0)} (plan arithmetic, not a forecast).
            </p>
            <div className="sp-stack" style={{ gap: 8 }}>
              <div className="sp-bar-row">
                <span>If the plan target is reached</span>
                <div><i style={{ width: `${(gain / top) * 100}%`, background: 'var(--sp-muted, #8a94a6)' }} /></div>
                <b>+₹{inr(gain, 0)}</b>
              </div>
              <div className="sp-bar-row">
                <span>If the plan stop is reached</span>
                <div><i style={{ width: `${(loss / top) * 100}%`, background: 'var(--sp-red)' }} /></div>
                <b className="sp-neg">−₹{inr(loss, 0)}</b>
              </div>
            </div>
            <p className="sp-small">All figures are after charges. Money put in: ₹{inr(m.invested ?? 0, 0)}.</p>
          </>
        )}
      </section>

      <section className="sp-card sp-stack" aria-label="Is anything coming up?">
        <h3 className="sp-h3">Is anything coming up?</h3>
        {!brief && <p className="sp-small">Loading…</p>}
        {brief && events.length === 0 && <p className="sp-bigtext">{brief.q5_events.available ? NO_EVENTS : brief.q5_events.answer}</p>}
        {events.length > 0 && (
          <>
            <p className="sp-bigtext">{events[0]!.plain}</p>
            <div className="sp-eventline" aria-hidden="true">
              <div className="sp-eventline-track" />
              <small style={{ left: 0 }}>Today</small>
              {events.map((e) => (
                <div
                  key={`${e.kind}-${e.date}`}
                  className="sp-eventline-dot"
                  style={{ left: `calc(${Math.min(100, (e.trading_days_away / 15) * 100)}% - 10px)` }}
                />
              ))}
              <small style={{ right: 0 }}>Day 15</small>
            </div>
            {events.slice(1).map((e) => (
              <p key={`${e.kind}-${e.date}`} className="sp-small">{e.plain}</p>
            ))}
          </>
        )}
      </section>

      <section className="sp-card sp-stack" aria-label="Has this kind of idea worked before?">
        <h3 className="sp-h3">Has this kind of idea worked before?</h3>
        {!brief && <p className="sp-small">Loading…</p>}
        {ev && (
          <>
            <p className="sp-bigtext">{ev.answer}</p>
            <div className="sp-boxes" aria-hidden="true">
              <i /><i /><i /><i /><i />
            </div>
            <p className="sp-small">Each box fills in when a similar idea finishes. Not shown as proof unless it says Proven.</p>
          </>
        )}
      </section>
    </div>
  )
}
