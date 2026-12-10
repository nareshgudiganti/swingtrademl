// Brain and model score history of one Groww holding (#686), shown on the stock page. Reads the scores saved
// at the time (nothing is recomputed). Only the Groww account owner gets an answer; for anyone else, and for a
// stock that is not a Groww holding, this renders nothing. Display only.


import { api } from '../api/client'
import { NotInPlan, useRouteAccess, useRouteQuery } from '../lib/capabilities'
import { researchLabel } from './growwResearch'
import type { GrowwHoldingHistory, GrowwHistorySession } from '../api/types'
import { formatDate } from '../lib/format'
import { type ChainNode, type ChainState, ProgressChain } from './ProgressChain'
import { Card } from './ui'

const WORD_PLAIN: Record<string, string> = {
  HOLD: 'Keep it',
  MONITOR: 'Keep it, watch closely',
  REDUCE: 'Sell some',
  EXIT: 'Sell it all',
}

// #386 part 2: the day chain above the table. Colour follows the Brain's word for the holding; every circle also
// carries an icon and the word itself.
const WORD_CHAIN: Record<string, { state: ChainState; sub: string }> = {
  HOLD: { state: 'done', sub: 'Keep it' },
  MONITOR: { state: 'waiting', sub: 'Watch closely' },
  REDUCE: { state: 'blocked', sub: 'Sell some' },
  EXIT: { state: 'failed', sub: 'Sell it all' },
}
const CHAIN_DAYS = 15

function shortDay(iso: string) {
  const d = new Date(`${iso}T00:00:00`)
  return d.toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })
}

/** One circle per market day, oldest first, the last 15 days; the newest is the current one. Nothing is filled
 * in for a day that saved nothing. */
export function holdingChainNodes(sessions: GrowwHistorySession[]): ChainNode[] {
  const shown = sessions.slice(-CHAIN_DAYS)
  return shown.map((s, i) => {
    const current = i === shown.length - 1
    const label = shortDay(s.session_date)
    if (s.missing)
      return { key: s.session_date, label, sub: 'Nothing saved', state: 'unavailable', current,
        detail: `${formatDate(s.session_date)}: Nothing was saved for this day.` }
    const w = s.brain ? WORD_CHAIN[s.brain.word] : undefined
    if (!w)
      return { key: s.session_date, label, sub: s.brain ? s.brain.word : 'Brain not saved', state: 'unavailable', current,
        detail: `${formatDate(s.session_date)}: ${s.brain ? s.brain.word : 'the Brain word was not saved'}.` }
    return { key: s.session_date, label, sub: w.sub, state: w.state, current,
      detail: `${formatDate(s.session_date)}: Brain says ${w.sub.toLowerCase()}.` }
  })
}

function modelText(s: GrowwHistorySession) {
  if (!s.model) return 'Not saved'
  const h = s.model.horizon_days != null ? `${s.model.horizon_days}-day model` : 'horizon not saved'
  const v = s.model.version ?? 'version not saved'
  return `${Math.round(s.model.score)}% (${v}, ${h})`
}

function deltaText(s: GrowwHistorySession) {
  if (s.new_segment) return 'New model: no change shown'
  if (s.delta == null || s.delta === 0) return ''
  return `${s.delta > 0 ? '+' : '−'}${Math.abs(s.delta)} points`
}

export function GrowwHoldingHistoryView({ data }: { data: GrowwHoldingHistory }) {
  const h = data.holding
  if (!h) return null
  const since = `Holding since ${formatDate(h.start_date)}${h.start_known ? '' : ' (buy date not known: the day Groww first showed it)'}`
  const research = researchLabel(h.recommendation)
  if (!data.analysis_available) {
    return (
      <Card title="Your Groww holding: score history" sub={since}>
        {research && <p className="tm-dim">{research}</p>}
        <p className="tm-dim" data-testid="groww-history-unavailable">
          Analysis unavailable: this holding is not matched to a stock we score yet.
        </p>
      </Card>
    )
  }
  const coverage = data.coverage_start
    ? `Saved scores start on ${formatDate(data.coverage_start)}; earlier days were not saved.`
    : 'No scores have been saved for this holding yet.'
  return (
    <Card title="Your Groww holding: score history" sub={`${since}. ${coverage}`}>
      {research && <p className="tm-dim">{research}</p>}
      {data.sessions.length === 0 ? (
        <p className="tm-dim">No market session has closed since this holding started.</p>
      ) : (
        <>
        <ProgressChain
          nodes={holdingChainNodes(data.sessions)}
          label={`What the Brain said about ${h.symbol}, day by day`}
          testId="groww-history-chain"
        />
        <div className="tm-table-wrap">
          <table className="tm-table" data-testid="groww-history">
            <thead>
              <tr>
                <th>Day</th>
                <th>Brain says</th>
                <th>Model score</th>
                <th>What to do and why</th>
              </tr>
            </thead>
            <tbody>
              {data.sessions.map((s) => (
                <tr key={s.session_date}>
                  <td>
                    {formatDate(s.session_date)}
                    {s.plan_day != null && <div className="tm-dim">{`Day ${s.plan_day}`}</div>}
                  </td>
                  {s.missing ? (
                    <td colSpan={3} className="tm-dim">
                      Nothing was saved for this day.
                    </td>
                  ) : (
                    <>
                      <td>{s.brain ? (WORD_PLAIN[s.brain.word] ?? s.brain.word) : 'Not saved'}</td>
                      <td>
                        {modelText(s)}
                        {deltaText(s) && <div className="tm-dim">{deltaText(s)}</div>}
                      </td>
                      <td>
                        {s.action ? s.action.text : '–'}
                        {s.action?.reason && <div className="tm-dim">{s.action.reason}</div>}
                      </td>
                    </>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        </>
      )}
    </Card>
  )
}

export function GrowwHoldingHistoryCard({ symbol }: { symbol: string }) {
  const q = useRouteQuery('groww_history', {
    queryKey: ['groww-history', symbol],
    queryFn: () => api.growwHistory(symbol),
    enabled: !!symbol,
    retry: false,
    staleTime: 60_000,
  })
  const { allowed } = useRouteAccess('groww_history')
  if (!allowed) return <NotInPlan what="Your Groww history for this stock" />
  if (!q.data) return null
  return <GrowwHoldingHistoryView data={q.data} />
}
