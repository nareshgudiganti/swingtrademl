import { ScoreExplainBox } from '../ScoreExplainBox'
import { StockIntelPanel } from '../StockIntelPanel'
import { useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'

import { api } from '../../api/client'
import { RouteGate, useRouteQuery } from '../../lib/capabilities'
import type { BrainDecision } from '../../api/types'
import type { Action } from '../types'
import { barsFrom } from '../live-stock'
import { finalWord, shownWord, stockSituations, useBrainStatus, useLatestRun, useWhy } from '../live'
import { wordClassName, wordTone } from '../vocab'
import { WhyAsOfLines } from '../WhyAsOfLines'
import { Term, TermIf, WordTag } from '../term'
import ScoreTrail from '../ScoreTrail'
import { ScoreRecipes } from '../ScoreRecipes'
import { Confirm } from '../Confirm'
import { CapFlag, useSymbolCaps } from '../cap'
import { ActionPill, BrainGate, Candles, Card, CheckItem, Icon, NotConnected, Seg, Tabs, Tag, inr, signed, toneClass } from '../ui'
import { PageState, QueryNotice } from '../PageState'
import { pickState } from '../stateRules'
import { WhatWouldChange } from '../WhatWouldChange'
import { IdeaExplain } from '../IdeaExplain'
import { usePlan } from '../../lib/plan'
import { StockBriefForSymbol } from '../beginner/StockBrief'
import { isActionable, experimentNote, isExperiment, isExperimentTrade, predictionHorizon } from '../recommendation'
import { forecastAndHold } from '../scoreVsPlan'
import { HorizonFlags } from '../horizonFlags'
import { GrowwHoldingHistoryCard } from '../GrowwHoldingHistory'
import { SCORE_HINT, decisionScore, scoreLabel, scoreLabelLong, withoutScorePercent } from '../scoreText'

// bx1 + bx3 + bx8: six plain questions (with ₹ at stake for a TRADE idea and what is coming up). Read-only
// (/beginner/stock). No plan opens /beginner to members, so only accounts that see the whole app get it.
function PlainBrief({ symbol }: { symbol: string }) {
  const { seesAll } = usePlan()
  if (!seesAll || !symbol) return null
  return (
    <Card title="In plain words" sub="Six simple questions about this stock, answered from stored data">
      <StockBriefForSymbol symbol={symbol} />
    </Card>
  )
}

const TABS = ['Overview', 'Technical', 'Fundamental', 'AI Analysis', 'Similar Cases', 'News', 'Options'] as const
type TabId = (typeof TABS)[number]

const RANGES = ['1M', '3M', '6M', '1Y'] as const
type Range = (typeof RANGES)[number]
const RANGE_DAYS: Record<Range, number> = { '1M': 22, '3M': 66, '6M': 132, '1Y': 252 }

// Most careful first — same order as the brain console. The owner may only
// move a decision toward caution, never toward more risk.
const IDEA_ORDER = ['AVOID', 'WAIT', 'WATCH', 'TRADE']
const HOLDING_ORDER = ['EXIT', 'REDUCE', 'MONITOR', 'HOLD']

const WORD_PLAIN: Record<string, string> = {
  TRADE: 'Buy it',
  WATCH: 'Not yet, keep an eye on it',
  WAIT: 'Wait, nothing to do',
  AVOID: 'Stay away',
  HOLD: 'Keep it, the plan is working',
  MONITOR: 'Keep it, but watch closely',
  REDUCE: 'Sell some',
  EXIT: 'Sell it all',
}

export function Overrule({ decision }: { decision: BrainDecision }) {
  const queryClient = useQueryClient()
  const order = decision.kind === 'idea' ? IDEA_ORDER : HOLDING_ORDER
  const options = order.slice(0, order.indexOf(finalWord(decision)))
  const [word, setWord] = useState(options[options.length - 1] ?? '')
  const [asking, setAsking] = useState(false)

  return (
    <div className="tm-overrule">
      {decision.overruled_word && (
        <p className="tm-note tm-overrule-done">
          Changed by {decision.overruled_by ?? 'you'}: {decision.word} → {decision.overruled_word}
          {decision.overrule_reason ? ` — “${decision.overrule_reason}”` : ''}
        </p>
      )}
      {options.length === 0 ? (
        <p className="tm-dim">This is already the most careful word, so there is nothing to change.</p>
      ) : (
        <>
          <div className="tm-stat-label">Disagree? Make it more careful</div>
          <p className="tm-dim tm-overrule-hint">You can only make the brain more careful, never less. You must say why.</p>
          <div className="tm-action-row">
            <select className="tm-input" value={word} onChange={(e) => setWord(e.target.value)} aria-label="New decision">
              {options.map((w) => (
                <option key={w} value={w}>
                  {w} — {WORD_PLAIN[w]}
                </option>
              ))}
            </select>
            <button className="tm-btn" onClick={() => setAsking(true)}>
              Change decision
            </button>
          </div>
        </>
      )}
      {asking && (
        <Confirm
          title={`Change the decision on ${decision.symbol}?`}
          confirmLabel="Change decision"
          reason={{ label: 'Why are you changing it?', placeholder: 'e.g. results are due next week' }}
          onConfirm={async (reason) => {
            await api.brainOverrule(decision.id, word, reason)
            // The chosen word is now the final one; the next valid choice is one step more cautious.
            setWord(order[order.indexOf(word) - 1] ?? '')
            for (const key of ['brainLatest', 'brainWhy', 'brainRuns', 'brainTrack']) {
              queryClient.invalidateQueries({ queryKey: [key] })
            }
          }}
          onClose={() => setAsking(false)}
        >
          The brain said {finalWord(decision)}. You are changing it to {word} ({WORD_PLAIN[word]}).{' '}
          {decision.kind === 'idea'
            ? 'If a buy of this stock is waiting for your OK, or was approved but not placed yet, it will not happen, and the brain’s buy becomes a hold. '
            : 'This changes the brain’s advice on a stock you hold. '}
          Nothing you already own is sold by this change, and it can only ever move toward caution.
        </Confirm>
      )}
    </div>
  )
}

export default function StockDetail() {
  return (
    <BrainGate>
      <StockDetailBody />
    </BrainGate>
  )
}

function StockDetailBody() {
  const { symbol: rawSymbol } = useParams()
  const symbol = (rawSymbol ?? '').toUpperCase()
  const caps = useSymbolCaps()

  const status = useBrainStatus()
  const latest = useLatestRun()
  const run = latest.data
  const fromRun = run?.decisions.find((d) => d.symbol.toUpperCase() === symbol)
  // ux10: an idea from today's run is shown by its place among today's ideas, never as a % chance.
  const dayScores =
    fromRun?.kind === 'idea' ? run?.decisions.filter((d) => d.kind === 'idea').map((d) => decisionScore(d)) : undefined
  const why = useWhy(status === 'live' && !fromRun && symbol ? symbol : undefined)

  const [tab, setTab] = useState<TabId>('Overview')
  const [range, setRange] = useState<Range>('3M')
  const candlesQ = useRouteQuery('candles', {
    queryKey: ['candles', symbol, RANGE_DAYS[range]],
    queryFn: () => api.candles(symbol, RANGE_DAYS[range]),
    enabled: !!symbol,
  })
  const trailQ = useRouteQuery('score_trail', {
    queryKey: ['stock-score-trail', symbol],
    queryFn: () => api.stockScoreTrail(symbol),
    enabled: !!symbol,
    retry: false,
  })
  const bars = useMemo(() => barsFrom(candlesQ.data ?? []), [candlesQ.data])

  const stillLookingUp = !fromRun && why.isLoading
  if (stillLookingUp) {
    return (
      <div className="tm-page">
        <p className="tm-dim">Looking up {symbol}…</p>
      </div>
    )
  }

  const lookupFailed = !fromRun && why.isError && why.data === undefined
  if (lookupFailed) {
    const kind = pickState(why)
    return (
      <div className="tm-page">
        <Card title={kind === 'not-found' ? symbol || 'Unknown stock' : 'Could not reach the brain'}>
          <PageState
            kind={kind === 'ready' || kind === 'empty' ? 'error' : kind}
            what={`what the brain thinks of ${symbol}`}
            reason={`The brain has nothing stored for ${symbol}. Check the name, or pick a stock from Opportunities.`}
            error={why.error}
            onRetry={why.refetch}
          />
        </Card>
      </div>
    )
  }

  const decision: BrainDecision | undefined = fromRun ?? why.data?.decision ?? undefined
  if (!decision) {
    return (
      <div className="tm-page">
        <Link to="/trademind/opportunities" className="tm-link tm-flex" style={{ gap: 2, marginBottom: '0.8rem' }}>
          <Icon.Back size={14} /> Opportunities
        </Link>
        <Card title={symbol || 'Unknown stock'}>
          <PageState kind="empty" reason="The brain made no decision for this stock today, so there is nothing to show." />
        </Card>
        <div style={{ marginTop: '0.9rem' }}>
          <PlainBrief symbol={symbol} />
        </div>
        <StockIntelPanel symbol={symbol} />
      </div>
    )
  }

  const experiment = decision.kind === 'idea' && isExperiment(decision)
  const note = experiment ? experimentNote(decision) : null
  const situations = stockSituations(run!, symbol)
  const currentPrice = bars.length > 0 ? bars[bars.length - 1]!.c : undefined
  const prevClose = bars.length > 1 ? bars[bars.length - 2]!.c : undefined
  const changePct = currentPrice != null && prevClose != null ? ((currentPrice - prevClose) / prevClose) * 100 : undefined
  const refPrice = currentPrice ?? decision.entry_low ?? undefined
  const targetPct = decision.target != null && refPrice != null ? ((decision.target - refPrice) / refPrice) * 100 : undefined
  const stopPct = decision.stop != null && refPrice != null ? ((decision.stop - refPrice) / refPrice) * 100 : undefined

  const chart = (
    <RouteGate id="candles" what="Price history">
    {candlesQ.isError && candlesQ.data === undefined ? (
      <Card className="tm-span-2" title="Price chart">
        <QueryNotice q={candlesQ} what="the price history" />
      </Card>
    ) : candlesQ.data !== undefined && bars.length === 0 ? (
      <NotConnected what="Price chart" reason="No stored price history for this stock yet." />
    ) : (
      <Card
        className="tm-span-2"
        title={<span className="tm-dim" style={{ fontWeight: 500 }}>{symbol} · daily price</span>}
        action={<Seg<Range> small active={range} onChange={setRange} options={RANGES.map((r) => ({ id: r, label: r }))} />}
      >
        {candlesQ.data === undefined ? (
          <QueryNotice q={candlesQ} what="the price history" />
        ) : (
          <>
            <QueryNotice q={candlesQ} what="the price history" />
            <Candles bars={bars} height={300} target={decision.target ?? undefined} stop={decision.stop ?? undefined} />
          </>
        )}
      </Card>
    )}
    </RouteGate>
  )

  return (
    <div className="tm-page">
      <div className="tm-flex tm-wrap" style={{ marginBottom: '0.8rem', gap: '0.9rem' }}>
        <Link to="/trademind/opportunities" className="tm-link tm-flex" style={{ gap: 2 }}>
          <Icon.Back size={14} /> Opportunities
        </Link>
        <span className="tm-icon-badge" style={{ borderColor: 'rgba(79,140,255,.6)', color: 'var(--tm-blue)' }}>
          <Icon.Target />
        </span>
        <span style={{ fontSize: '1.25rem', fontWeight: 700 }}>
          {symbol}
          <CapFlag tier={caps.get(symbol)} gap />
        </span>
        {currentPrice != null && (
          <span className="tm-num" style={{ fontSize: '1.15rem', fontWeight: 600 }}>
            ₹{inr(currentPrice)}
          </span>
        )}
        {changePct != null && (
          <span className={`tm-num ${toneClass(changePct)}`} style={{ fontWeight: 600 }}>
            {signed(changePct)}
          </span>
        )}
        {decision.kind === 'idea' && isExperiment(decision) ? (
          <Tag tone="amber">Research experiment</Tag>
        ) : decision.kind === 'idea' ? (
          <ActionPill action={shownWord(decision) as Action} />
        ) : (
          <WordTag word={shownWord(decision)} />
        )}
        {decisionScore(decision) != null && (
          <Term k="model_score">
            <span title={SCORE_HINT}>
              <Tag tone="violet">{scoreLabel(decisionScore(decision), dayScores)}</Tag>
            </span>
          </Term>
        )}
      </div>

      <Tabs tabs={TABS} active={tab} onChange={setTab} />

      {tab === 'Overview' && (
        <div className="tm-grid">
          <div className="tm-grid tm-cols-3">
            {chart}
            <Card glow title={experiment ? 'Research experiment' : 'TradeMind Decision'}>
              {!fromRun && <WhyAsOfLines why={why.data} decision={decision} />}
              {note && (
                <div className="tm-callout" data-part="experiment" style={{ marginBottom: '0.6rem' }}>
                  <div className="tm-strong">{note.label}</div>
                  <div>{note.reason}</div>
                </div>
              )}
              {decision.reasons.length > 0 ? (
                decision.reasons.map((r, i) => (
                  <CheckItem key={i} tone={wordTone(shownWord(decision))}>
                    {withoutScorePercent(r)}
                  </CheckItem>
                ))
              ) : (
                <p className="tm-dim">No reasons recorded for this decision.</p>
              )}
              {decision.evidence_text && <p className="tm-note" style={{ marginTop: '0.7rem' }}>{withoutScorePercent(decision.evidence_text)}</p>}
              <WhatWouldChange decision={decision} />
              <Overrule decision={decision} />
              <div className="tm-grid tm-cols-2" style={{ marginTop: '0.9rem', gap: '0.7rem' }}>
                {isActionable(decision) && decision.entry_low != null && (
                  <div>
                    <div className="tm-stat-label">
                      <Term k="buy_zone">Buy around</Term>
                    </div>
                    <div className="tm-stat-value">
                      ₹{inr(decision.entry_low, 0)}
                      {decision.entry_high != null && decision.entry_high !== decision.entry_low ? `–₹${inr(decision.entry_high, 0)}` : ''}
                    </div>
                  </div>
                )}
                {decision.target != null && (
                  <div>
                    <div className="tm-stat-label">
                      <Term k="target">Plan target</Term>
                    </div>
                    <div className="tm-stat-value tm-pos">
                      ₹{inr(decision.target, 0)} {targetPct != null && <small>({signed(targetPct, 0)})</small>}
                    </div>
                  </div>
                )}
                {decision.stop != null && (
                  <div>
                    <div className="tm-stat-label">
                      <Term k="stop_loss">Plan stop</Term>
                    </div>
                    <div className="tm-stat-value tm-neg">
                      ₹{inr(decision.stop, 0)} {stopPct != null && <small>({signed(stopPct, 0)})</small>}
                    </div>
                  </div>
                )}
                {isActionable(decision) && decision.qty != null && (
                  <div>
                    <div className="tm-stat-label">Shares suggested</div>
                    <div className="tm-stat-value">{decision.qty}</div>
                  </div>
                )}
                <div>
                  <div className="tm-stat-label">
                    <Term k="horizon">Horizon</Term>
                  </div>
                  <div className="tm-stat-value" style={{ color: 'var(--tm-violet)' }}>
                    {(() => {
                      const fh = forecastAndHold(decision.horizon_days, predictionHorizon(decision))
                      return (
                        <>
                          {fh.forecast}
                          {fh.forecast && fh.hold ? <br /> : null}
                          {fh.hold}
                        </>
                      )
                    })()}
                  </div>
                  <HorizonFlags compact holdDays={decision.horizon_days} scoreHorizon={predictionHorizon(decision)} />
                </div>
              </div>
            </Card>
          </div>

          <PlainBrief symbol={symbol} />

          <IdeaExplain decision={decision} runId={fromRun ? run?.run_id : undefined} />

          <Card title="Strength score, day by day" sub="How strongly the model liked this stock each day it was checked">
            <RouteGate id="score_trail" what="Score trail">
            {trailQ.data === undefined ? (
              <QueryNotice
                q={trailQ}
                what="the daily scores"
                notFound="No daily scores saved for this stock yet. The list starts with the next daily check."
              />
            ) : trailQ.data.score_trail.length === 0 ? (
              <PageState
                kind="empty"
                reason="No daily scores saved for this stock yet. The list starts with the next daily check."
              />
            ) : (
              <ScoreTrail
                p={{
                  entry_confidence: null,
                  last_confidence: trailQ.data.last_score,
                  score_trail: trailQ.data.score_trail,
                  score_band: trailQ.data.score_band,
                }}
              />
            )}
            </RouteGate>
          </Card>

          <GrowwHoldingHistoryCard symbol={symbol} />
          <ScoreRecipes symbol={symbol} />

          <div className="tm-grid tm-cols-2">
            <Card title="Situations recognised for this stock">
              {situations.length === 0 ? (
                <p className="tm-dim">No recognised situation for this stock right now.</p>
              ) : (
                <div className="tm-rows">
                  {situations.map((s, i) => (
                    <div key={i} className="tm-row" style={{ alignItems: 'flex-start' }}>
                      <span>
                        <div className="tm-strong">
                          {s.label}
                          {s.is_unknown ? ' — never seen before' : ''}
                        </div>
                        {s.evidence.map((e, j) => (
                          <div key={j} className="tm-faint">{e}</div>
                        ))}
                      </span>
                      {s.suggest_defensive && <Tag tone="amber">Suggests caution</Tag>}
                    </div>
                  ))}
                </div>
              )}
            </Card>
            <NotConnected
              what="AI scores"
              reason="Not connected yet — the brain gives one model score and a word, not separate technical, fundamental and sentiment scores."
            />
          </div>
        </div>
      )}

      {tab === 'Technical' && (
        <div className="tm-grid tm-cols-3">
          {chart}
          <NotConnected what="What the chart says" reason="Technical indicators (RSI, MACD, moving averages…) are not connected yet." />
        </div>
      )}

      {tab === 'Fundamental' && (
        <NotConnected what="Fundamentals" reason="Fundamentals are not connected yet — the brain does not read company results." />
      )}

      {tab === 'AI Analysis' && (
        <div className="tm-grid tm-cols-2">
          <Card glow title="Why the brain decided this">
            {decision.reasons.length > 0 ? (
              decision.reasons.map((r, i) => (
                <CheckItem key={i} tone={wordTone(shownWord(decision))}>
                  {withoutScorePercent(r)}
                </CheckItem>
              ))
            ) : (
              <p className="tm-dim">No reasons recorded for this decision.</p>
            )}
            {decision.evidence_text && <p className="tm-note" style={{ marginTop: '0.7rem' }}>{withoutScorePercent(decision.evidence_text)}</p>}
          </Card>
          <Card title="In plain words">
            {isExperimentTrade(decision) ? (
              <p style={{ marginTop: 0 }}>
                {symbol}: <strong>{experimentNote(decision).label}.</strong> {experimentNote(decision).reason}
              </p>
            ) : (
            <p style={{ marginTop: 0 }}>
              TradeMind {decision.kind === 'idea' ? 'suggests' : 'currently has'}{' '}
              <strong className={wordClassName(shownWord(decision))}>
                <TermIf k={shownWord(decision)}>{shownWord(decision)}</TermIf>
              </strong>{' '}
              for {symbol}
              {decision.confidence != null && (
                <>
                  {' '}
                  (<strong title={SCORE_HINT}>{scoreLabelLong(decision.confidence, dayScores)}</strong>)
                </>
              )}
              .
            </p>
            )}
            <div style={{ marginTop: '1rem' }}>
              <Link className="tm-btn" to={`/trademind/ai/${encodeURIComponent(symbol)}`}>
                Open full reasoning
              </Link>
            </div>
          </Card>
        </div>
      )}

      {tab === 'Similar Cases' &&
        (decision.evidence_text?.includes('Similar cases') ? (
          <Card glow title="Times this looked the same before" sub="What the brain found in similar past situations">
            <p className="tm-dim">{withoutScorePercent(decision.evidence_text)}</p>
          </Card>
        ) : (
          <NotConnected what="Similar cases" reason="The brain hasn't recorded similar-case evidence for this decision." />
        ))}

      {tab === 'News' && (
        <NotConnected what="Recent news" reason="News is not connected yet — the brain does not read news." />
      )}

      {tab === 'Options' && (
        <NotConnected what="Options" reason="Options data is not connected yet — the brain does not read the options chain." />
      )}

      <StockIntelPanel symbol={symbol} securityId={decision.security_id} />
      <ScoreExplainBox symbol={symbol} securityId={decision.security_id} />
    </div>
  )
}
