// Forward paper Journal, E-c: pick one paper position and read it day by day: the price mark, the model's score (with
// that score's own model name and version), the Brain's own score, the evidence, and the Brain's day. Held-back ideas
// are NOT positions and are not listed here. Display only: everything is stored; a missing part says "Not available".
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'

import { api } from '../api/client'
import { Card } from './ui'
import { QueryNotice } from './PageState'
import { inrText } from './paperObservatory'
import {
  NOT_AVAILABLE, brainWords, evidenceLine, modelWords,
  type PositionDay, type PositionHistory, type PositionRef,
} from './paperForwardPositions'

const key = (p: PositionRef) => `${p.portfolio}|${p.security_id}|${p.opened_on}`

export function PositionTrailCard({ runKey }: { runKey: string }) {
  const [picked, setPicked] = useState<string | null>(null)
  const list = useQuery({ queryKey: ['paper-positions', runKey], queryFn: () => api.paperPositions(runKey) })
  const positions = list.data?.positions ?? []
  const chosen = positions.find((p) => key(p) === picked) ?? positions[0]
  const history = useQuery({
    queryKey: ['paper-position', runKey, chosen ? key(chosen) : null],
    queryFn: () => api.paperPosition(runKey, chosen!.portfolio, chosen!.security_id, chosen!.opened_on),
    enabled: !!chosen,
  })
  return (
    <>
      <Card title="One position, day by day" sub="Pick a paper holding. Ideas that were held back are not positions: they stay in the day's Held back table">
        <QueryNotice q={list} what="the positions" />
        {list.data && positions.length === 0 && <p className="tm-dim" data-testid="paper-position-none">No paper position has been opened yet.</p>}
        {positions.length > 0 && (
          <div className="tm-toolbar">
            <label className="tm-pos-pick">Position{' '}
              <select className="tm-select tm-pos-select" data-testid="paper-position-pick" value={chosen ? key(chosen) : ''} onChange={(e) => setPicked(e.target.value)}>
                {positions.map((p) => (
                  <option key={key(p)} value={key(p)}>
                    {p.symbol} · {p.portfolio} · {p.opened_on} to {p.state === 'open' ? 'now' : p.closed_on}
                  </option>
                ))}
              </select>
            </label>
          </div>
        )}
      </Card>
      {chosen && <QueryNotice q={history} what="this position" notFound="This position is not stored." />}
      {history.data && <PositionTrailView h={history.data} />}
    </>
  )
}

const dayRow = (d: PositionDay): (string | number)[] => [
  d.date,
  d.events.length ? d.events.join(', ') : '—',
  d.mark ? `${inrText(d.mark.mark)} × ${d.mark.qty}${d.mark.half_done ? ' (half sold)' : ''}${d.mark.stale ? ' (old price)' : ''}` : NOT_AVAILABLE,
  modelWords(d.model),
  brainWords(d.brain),
  evidenceLine(d.evidence, d.inputs_complete),
  d.brain_day ? `${d.brain_day.banner}${d.brain_day.approved_this_stock ? ' · approved this stock' : ''}` : '—',
]

export function PositionTrailView({ h }: { h: PositionHistory }) {
  const head = ['Day', 'What happened', 'Price × shares', 'Model score', 'Brain score', 'Evidence', 'Brain’s day']
  const pastTest = h.days.find((d) => d.evidence?.research_note)?.evidence?.research_note
  return (
    <Card
      title={`${h.symbol} in ${h.portfolio}`}
      sub={`${h.state === 'open' ? 'Still held' : `Sold ${h.closed_on}`} · bought ${h.opened_on} · run model ${h.run_model.name ?? 'not recorded'}${h.run_model.version ? ` ${h.run_model.version}` : ''}`}
    >
      {!h.profile_read && (
        <p className="tm-dim" data-testid="paper-position-noprofile">
          The stock’s score history could not be read, so model and Brain scores are Not available.
        </p>
      )}
      <div className="tm-table-wrap" tabIndex={0} role="region" aria-label="Table, scroll sideways to see more">
        <table className="tm-table tm-pos-days" data-testid="paper-position-days">
          <thead><tr>{head.map((c) => <th key={c} className={c === 'Day' ? 'tm-pos-day' : undefined}>{c}</th>)}</tr></thead>
          <tbody>{h.days.map((d) => <tr key={d.date}>{dayRow(d).map((c, j) => <td key={j} className={j === 0 ? 'tm-pos-day' : 'tm-pos-cell'}>{c}</td>)}</tr>)}</tbody>
        </table>
      </div>
      {pastTest && <p className="tm-dim">Evidence column: {pastTest}</p>}
      <p className="tm-dim">{h.note} Scores are different questions and are never merged: the model’s is its own ranking, the Brain’s is its own assessment.</p>
    </Card>
  )
}
