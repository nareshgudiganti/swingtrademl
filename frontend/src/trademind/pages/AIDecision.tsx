import { useState, type ReactNode } from 'react'
import { useParams, useSearchParams } from 'react-router-dom'

import { useStockBrief } from '../beginner/api'
import MoneyAtStake from '../beginner/MoneyAtStake'
import type { MoneyAtStakeData } from '../beginner/types'
import { isActionable, experimentNote, isExperiment } from '../recommendation'
import { usePlan } from '../../lib/plan'
import { dayLabel, pastDay, todayIst } from '../historyDay'
import { finalWord, shownWord, ideasFrom, useBrainStatus, useLatestRun, useRunTrace, useWhy, useWhyOn } from '../live'
import { MODULE_PLAIN, STEP_LABEL, moduleName, traceLine, wordClassName, wordTone } from '../vocab'
import { WhyAsOfLines } from '../WhyAsOfLines'
import { TrackRecord, chancePercent, chanceScale, chanceText, chanceTitle } from '../honest'
import { IdeaExplain } from '../IdeaExplain'
import { BrainGate, Card, CheckItem, Icon, NotConnected, Tabs } from '../ui'
import { WhatWouldChange } from '../WhatWouldChange'
import { withoutScorePercent } from '../scoreText'

const OWNER_TABS = ['Summary', 'Evidence', 'Similar Cases', 'Model Output', 'Risk Analysis'] as const
const PRO_TABS = ['Summary', 'Risk Analysis'] as const
const STEP_ICONS = [Icon.Pulse, Icon.Target, Icon.Layers, Icon.Book, Icon.Chart, Icon.Shield, Icon.Bolt]

export default function AIDecision() {
  return (
    <BrainGate>
      <AIDecisionBody />
    </BrainGate>
  )
}

/** R05-T06: which day's answer the page shows. Today = the live answer (unchanged); a past day = that day's stored one. */
function HistoryDayPicker({ on, today, onPick }: { on: string | null; today: string; onPick: (day: string) => void }) {
  return (
    <div className="tm-history-day" data-part="history-day">
      <label className="tm-history-day-field">
        <span className="tm-dim">Brain answer for</span>
        <input
          type="date"
          className="tm-input"
          value={on ?? today}
          max={today}
          onChange={(e) => onPick(e.target.value)}
          aria-label="Day of the brain's answer"
        />
      </label>
      {on ? (
        <button type="button" className="tm-btn tm-btn-ghost" onClick={() => onPick(today)}>
          Back to today
        </button>
      ) : (
        <span className="tm-dim">Today. Pick an earlier day to see what the brain said then.</span>
      )}
    </div>
  )
}

function AIDecisionBody() {
  const { symbol: rawSymbol } = useParams()
  const { canManage } = usePlan()
  const ownerView = canManage
  const status = useBrainStatus()
  const latest = useLatestRun()
  const run = latest.data
  // No symbol in the URL (/trademind/ai): default to today's top idea,
  // same as Positions defaults to holdings[0] (F3).
  const defaultIdea = run && !rawSymbol ? ideasFrom(run)[0] : undefined
  const symbol = (rawSymbol ?? defaultIdea?.symbol ?? '').toUpperCase()
  // R05-T06: ?on=<past IST day> shows that day's stored answer. Anything else (none, today, a future or malformed day)
  // is today: the live behaviour below, unchanged.
  const [params, setParams] = useSearchParams()
  const [step, setStep] = useState(0)
  const today = todayIst()
  const on = pastDay(params.get('on'), today)
  const pickDay = (day: string) => {
    setStep(0) // another day's trace can be shorter
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev)
        const past = pastDay(day, today)
        if (past) next.set('on', past)
        else next.delete('on')
        return next
      },
      { replace: true },
    )
  }
  const stored = useWhyOn(status === 'live' && on && symbol ? symbol : undefined, on ?? undefined)
  // Today only: a past day never reads today's run, its trace or a fresh live answer.
  const fromRun = on ? undefined : run?.decisions.find((d) => d.symbol.toUpperCase() === symbol)
  // The symbol is already in the latest nightly run: read that run's stored
  // trace (fast) instead of asking the brain to reason about it again
  // (api.brainWhy triggers a fresh ~15s run). Only fall back to brainWhy
  // when the symbol isn't in the latest run.
  const runTrace = useRunTrace(ownerView && fromRun ? run?.run_id : undefined)
  const why = useWhy(!on && status === 'live' && !fromRun && symbol ? symbol : undefined)
  const page = (body: ReactNode) => (
    <div className="tm-page">
      {symbol && <HistoryDayPicker on={on} today={today} onPick={pickDay} />}
      {body}
    </div>
  )

  const tabs = ownerView ? OWNER_TABS : PRO_TABS
  type TabId = (typeof tabs)[number]
  const [tab, setTab] = useState<TabId>('Summary')

  // The rupees at stake are the server's (after charges), from the same stock brief the stock page reads. Asked for only
  // when this tab shows them: today's answer, for an idea that has a size.
  const todays = on ? undefined : (fromRun ?? why.data?.decision)
  const sized = todays != null && isActionable(todays) && (todays.qty ?? 0) > 0
  const brief = useStockBrief(tab === 'Risk Analysis' && sized ? symbol : '')

  const stillLookingUp = on ? stored.isLoading : fromRun ? runTrace.isLoading : why.isLoading
  if (stillLookingUp) {
    return page(
      <p className="tm-dim">
        Looking up {symbol || 'this stock'}
        {on ? ` for ${dayLabel(on)}` : ''}…
      </p>,
    )
  }

  const lookupFailed = on ? stored.isError : fromRun ? runTrace.isError : why.isError
  if (lookupFailed) {
    return page(
      <Card title="Could not reach the brain">
        <p className="tm-dim">Something went wrong talking to the brain. Try again shortly.</p>
      </Card>,
    )
  }

  const decision = on ? stored.data?.decision : (fromRun ?? why.data?.decision)
  // Only a reply the server marked as stored is called stored. (If this computer's clock is a day fast, its
  // "yesterday" is the server's today and the server answers live instead.)
  const storedDay = on && stored.data?.stored_for ? on : null
  if (on && !decision && symbol) {
    // A past day with nothing stored for this stock: say so, with the server's own reason.
    return page(
      <Card title={symbol}>
        <div data-part="no-stored-answer">
          <p className="tm-strong" style={{ marginTop: 0 }}>
            No stored answer for {symbol} on {dayLabel(on)}.
          </p>
          {stored.data?.note && <p className="tm-dim">{stored.data.note}</p>}
        </div>
      </Card>,
    )
  }
  if (!decision) {
    const noSymbolGiven = !rawSymbol
    return page(
      <Card title={noSymbolGiven ? 'No ideas yet' : symbol || 'Unknown stock'}>
        <p className="tm-dim">
          {noSymbolGiven ? 'The brain has no ideas to show right now.' : 'No decision for this stock today.'}
        </p>
      </Card>,
    )
  }

  const trace = ownerView ? ((on ? stored.data?.trace : fromRun ? runTrace.data?.trace : why.data?.trace) ?? []) : []
  const current = trace[step]
  const riskTrace = trace.filter((e) => e.step === 'risk')

  // #697: an idea that is not an actionable recommendation has no size for customers (qty is null) and is labelled as an experiment.
  const experiment = decision.kind === 'idea' && isExperiment(decision)
  const note = experiment ? experimentNote(decision) : null
  const qty = isActionable(decision) ? decision.qty : null
  // The brief reads the latest nightly run itself: its figures count only when they are about this same decision.
  const atStake: MoneyAtStakeData = on
    ? { available: false, why: 'worked out only for the latest answer' }
    : brief.data
      ? brief.data.q2_brain.decision?.id === decision.id
        ? brief.data.q4_money
        : { available: false, why: 'the figures are from a different brain run' }
      : { available: false, why: brief.isError ? 'could not load the figures' : 'still loading' }

  return page(
    <>
      {storedDay && (
        <div className="tm-callout" data-part="stored-answer" style={{ marginBottom: '0.8rem' }}>
          <div className="tm-strong">Stored answer for {dayLabel(storedDay)}</div>
          <div>This is what the brain said that day, read from its stored nightly run. It is not today’s advice.</div>
        </div>
      )}
      <div className={`tm-grid tm-ai-grid${ownerView ? '' : ' tm-ai-grid-pro'}`}>
        {ownerView && (
        <Card
          glow
          title="How the brain worked through this run"
          sub="The steps are the same for every stock in a run."
        >
          <div className="tm-chain">
            {trace.length > 0 ? (
              trace.map((e, i) => {
                const StepIcon = STEP_ICONS[i] ?? Icon.Check
                const last = i === trace.length - 1
                return (
                  <div
                    key={i}
                    className={`tm-chain-step ${last ? 'tm-final' : ''} ${i === step ? 'tm-active' : ''}`}
                    onClick={() => setStep(i)}
                  >
                    <span className="tm-chain-dot">{last ? <Icon.Check /> : <StepIcon />}</span>
                    <div>
                      <div className="tm-chain-title">{STEP_LABEL[e.step] ?? e.step}</div>
                      <div className="tm-chain-sub">{traceLine(e)}</div>
                    </div>
                  </div>
                )
              })
            ) : (
              <p className="tm-dim">No reasoning trace recorded for this run.</p>
            )}
          </div>
          {current && (
            <div className="tm-callout" style={{ marginTop: '0.4rem' }}>
              <div className="tm-dim" style={{ fontSize: '0.72rem' }}>
                Selected: {STEP_LABEL[current.step] ?? current.step}
              </div>
              <div className="tm-strong" style={{ marginBottom: 4 }} title={current.module_id}>
                {moduleName(current.module_id)}
              </div>
              <div>{MODULE_PLAIN[current.module_id]?.does}</div>
              <div className="tm-dim" style={{ marginTop: 4 }}>
                {current.reason && current.status !== 'shadow' && current.module_id !== 'fallback'
                  ? current.reason
                  : traceLine(current)}
              </div>
            </div>
          )}
        </Card>
        )}

        <Card glow title="AI Reasoning Details">
          <Tabs tabs={tabs} active={tab} onChange={setTab} />

          {tab === 'Summary' && (
            <>
              {!fromRun && !storedDay && <WhyAsOfLines why={on ? stored.data : why.data} decision={decision} />}
              {note && (
                <div className="tm-callout" data-part="experiment" style={{ marginBottom: '0.6rem' }}>
                  <div className="tm-strong">{note.label}</div>
                  <div>{note.reason}</div>
                </div>
              )}
              <p className="tm-strong" style={{ marginTop: 0 }}>
                {experiment ? (
                  <>
                    Research experiment for {symbol}: the Brain’s reading is{' '}
                    <span className={wordClassName(shownWord(decision))}>{shownWord(decision)}</span>, shown for information only
                  </>
                ) : (
                  <>
                    {storedDay ? `On ${dayLabel(storedDay)}, TradeMind` : 'TradeMind'}{' '}
                    {decision.kind === 'idea' ? (storedDay ? 'recommended' : 'recommends') : storedDay ? 'had' : 'currently has'}{' '}
                    <span className={wordClassName(shownWord(decision))}>{shownWord(decision)}</span> for {symbol}
                  </>
                )}
                {!experiment && chancePercent(decision) != null && (
                  <>
                    {' '}
                    with an estimated{' '}
                    <span title={chanceTitle(decision)}>{chanceText(decision)} chance</span> of reaching the target first; {chanceScale(decision)}
                  </>
                )}
                .
              </p>
              <TrackRecord decision={decision} />

              <div className="tm-card" style={{ marginTop: '1rem' }}>
                <div className="tm-card-head">
                  <h4 className="tm-card-title" style={{ color: '#8db4ff' }}>
                    Key Factors
                  </h4>
                </div>
                <div className="tm-rows">
                  {decision.reasons.length > 0 ? (
                    decision.reasons.map((r, i) => (
                      <div key={i} className="tm-row">
                        <span>{withoutScorePercent(r)}</span>
                      </div>
                    ))
                  ) : (
                    <p className="tm-dim">No reasons recorded for this decision.</p>
                  )}
                </div>
              </div>
              <WhatWouldChange decision={decision} />
              <div style={{ marginTop: '1rem' }}>
                {/* A past day has no "what changed since yesterday" here: runId stays unset, so no extra read. */}
                <IdeaExplain decision={decision} runId={fromRun ? run?.run_id : undefined} />
              </div>
            </>
          )}

          {tab === 'Evidence' &&
            (decision.evidence_text ? (
              <p className="tm-dim" style={{ whiteSpace: 'pre-wrap' }}>
                {withoutScorePercent(decision.evidence_text)}
              </p>
            ) : (
              <p className="tm-dim">No evidence text recorded for this decision.</p>
            ))}

          {tab === 'Similar Cases' &&
            (decision.evidence_text?.includes('Similar cases') ? (
              <p className="tm-dim">{withoutScorePercent(decision.evidence_text)}</p>
            ) : (
              <NotConnected what="Similar cases" reason="The brain hasn't recorded similar-case evidence for this decision." />
            ))}

          {tab === 'Model Output' && (
            <NotConnected
              what="Model output"
              reason="Individual model scores aren't connected yet — the brain reports one combined model score, not per-model votes."
            />
          )}

          {tab === 'Risk Analysis' && (
            <div className="tm-grid tm-cols-2">
              <div>
                {/* The verdict for THIS stock comes from the decision itself
                 * (did the risk gate bring its word down, and to what) —
                 * never from whether a shared run-level module "answered". */}
                <CheckItem tone={decision.downgraded_from != null ? 'warn' : wordTone(finalWord(decision))}>
                  {decision.downgraded_from != null
                    ? `Brought down from ${decision.downgraded_from} to ${finalWord(decision)}${
                        decision.downgrade_reason ? ` — ${withoutScorePercent(decision.downgrade_reason)}` : ''
                      }`
                    : `Passed the brain's risk check — stayed at ${finalWord(decision)}.`}
                </CheckItem>
                {riskTrace.length > 0 ? (
                  riskTrace.map((e, i) => (
                    <CheckItem key={i} tone="neutral">
                      {traceLine(e)}
                    </CheckItem>
                  ))
                ) : (
                  <p className="tm-dim">No risk-check step recorded for this run.</p>
                )}
              </div>
              {qty != null && qty > 0 ? (
                <div>
                  <dl className="tm-kv">
                    <dt>Shares suggested</dt>
                    <dd>{qty}</dd>
                  </dl>
                  <MoneyAtStake value={atStake} />
                </div>
              ) : (
                <NotConnected what="Money at risk" reason="No number of shares was suggested for this decision." />
              )}
            </div>
          )}
        </Card>
      </div>
    </>,
  )
}
