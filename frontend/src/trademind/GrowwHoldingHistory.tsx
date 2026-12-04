// Brain and model score history of one Groww holding (#686), shown on the stock page. Reads the scores saved
// at the time (nothing is recomputed). Only the Groww account owner gets an answer; for anyone else, and for a
// stock that is not a Groww holding, this renders nothing. Display only.

import { useQuery } from '@tanstack/react-query'

import { api } from '../api/client'
import type { GrowwHoldingHistory, GrowwHistorySession } from '../api/types'
import { formatDate } from '../lib/format'
import { Card } from './ui'

const WORD_PLAIN: Record<string, string> = {
  HOLD: 'Keep it',
  MONITOR: 'Keep it, watch closely',
  REDUCE: 'Sell some',
  EXIT: 'Sell it all',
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
  if (!data.analysis_available) {
    return (
      <Card title="Your Groww holding: score history" sub={since}>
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
      {data.sessions.length === 0 ? (
        <p className="tm-dim">No market session has closed since this holding started.</p>
      ) : (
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
      )}
    </Card>
  )
}

export function GrowwHoldingHistoryCard({ symbol }: { symbol: string }) {
  const q = useQuery({
    queryKey: ['groww-history', symbol],
    queryFn: () => api.growwHistory(symbol),
    enabled: !!symbol,
    retry: false,
    staleTime: 60_000,
  })
  if (!q.data) return null
  return <GrowwHoldingHistoryView data={q.data} />
}
