// Observatory card (V2-M02-T05): one stock's stored evidence, by date, in the order the server returns it. Owner
// only, read only; nothing is re-ordered, filled in or decided here. A 403 hides the card.
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'

import { api } from '../api/client'
import { Card } from './ui'
import { isNotAvailable } from './intelLabels'
import { timeText } from './evidenceReport'
import {
  basisText, cutoffParam, dayText, kindText, timelineSourceText,
  type EvidenceTimelineData, type TimelineEvent,
} from './evidenceTimeline'

export interface TimelineQuery {
  data?: EvidenceTimelineData | null
  error?: unknown
  isLoading?: boolean
}

const statusOf = (err: unknown): unknown => (err as { status?: unknown } | null)?.status

function EventRow({ e }: { e: TimelineEvent }) {
  return (
    <li data-testid="evt-event" data-kind={e.kind}>
      <b>{dayText(e.session_date)}</b> · {kindText(e.kind)}{e.horizon_days === null ? '' : ` · ${e.horizon_days}-day`}
      <div style={{ overflowWrap: 'anywhere' }}>{e.text}</div>
      <div className="tm-dim">Recorded at: {e.known_at ? timeText(e.known_at) : 'not available in this list'}</div>
      <div className="tm-dim" style={{ overflowWrap: 'anywhere' }}>
        From: {timelineSourceText(e.source)}{e.trace.table ? ` (${e.trace.table} #${e.trace.id})` : ''}
      </div>
    </li>
  )
}

/** Pure display of one timeline. */
export function EvidenceTimelineView({ q, canPickTime = true }: { q: TimelineQuery; canPickTime?: boolean }) {
  if (q.error) {
    if (isNotAvailable(q.error)) return null
    if (statusOf(q.error) === 404) return <p className="tm-dim" data-testid="evt-unknown-stock">No timeline was found for that symbol. Check the spelling, or try the stock's current symbol.</p>
    return (
      <p className="tm-neg" data-testid="evt-error">
        {statusOf(q.error) === 422
          ? 'That date and time cannot be used. Check the year, and pick a time that has already passed.'
          : 'Could not load the timeline. Nothing was changed. Try again.'}
      </p>
    )
  }
  if (q.isLoading) return <p className="tm-dim" data-testid="evt-loading">Loading…</p>
  const d = q.data
  if (!d) return <p className="tm-dim" data-testid="evt-empty">Nothing to show yet.</p>
  const hidden = d.redacted_fields?.length ?? 0
  return (
    <div data-testid="evt-body">
      <p data-testid="evt-basis"><b>{basisText(d.basis)}</b> · {d.symbol ?? 'No current symbol'} (stock number {d.security_id})</p>
      <p className="tm-dim">
        Days {dayText(d.window.since)} to {dayText(d.window.until)}, oldest first.
        {d.basis !== "today's view"
          ? ''
          : canPickTime
            ? ' Corrections to an earlier score are listed only when you pick a time.'
            : ' Corrections to an earlier score are not listed here; the Observatory timeline shows them for a chosen time.'}
      </p>
      {d.truncated && <p className="tm-neg" data-testid="evt-truncated">This list is cut short: some older entries are not shown.</p>}
      {hidden > 0 && <p className="tm-dim">Some text is hidden for safety ({hidden}).</p>}
      {d.events.length === 0 ? (
        <p className="tm-dim" data-testid="evt-empty">
          No dated records were found between {dayText(d.window.since)} and {dayText(d.window.until)}.
        </p>
      ) : (
        // the position is the key: the list is never re-ordered here
        <ul>{d.events.map((e, i) => <EventRow key={i} e={e} />)}</ul>
      )}
    </div>
  )
}

export default function EvidenceTimelineCard() {
  const [symbolInput, setSymbolInput] = useState('')
  const [timeInput, setTimeInput] = useState('')
  const [ask, setAsk] = useState<{ symbol: string; asKnownAt: string | null } | null>(null)
  const resolve = useQuery({
    queryKey: ['evt-resolve', ask?.symbol], queryFn: () => api.stockIntelligenceResolve(ask!.symbol), enabled: !!ask, retry: false,
  })
  const id = resolve.data?.security_id
  const timeline = useQuery({
    queryKey: ['evt', id, ask?.asKnownAt], queryFn: () => api.obsTimeline(id as number, ask!.asKnownAt), enabled: id !== undefined && !!ask, retry: false,
  })
  if (isNotAvailable(resolve.error) || isNotAvailable(timeline.error)) return null
  const q: TimelineQuery = resolve.error
    ? { error: resolve.error }
    : { data: timeline.data, error: timeline.error, isLoading: !!ask && (resolve.isLoading || timeline.isLoading) }
  return (
    <Card title="Timeline of evidence for one stock" sub="What was saved about the stock, day by day, and when it was saved. Read only; nothing is filled in.">
      <form onSubmit={(e) => { e.preventDefault(); if (symbolInput.trim()) setAsk({ symbol: symbolInput.trim().toUpperCase(), asKnownAt: cutoffParam(timeInput) }) }}>
        <input aria-label="Stock symbol" placeholder="Stock symbol, e.g. TCS" value={symbolInput} onChange={(e) => setSymbolInput(e.target.value)} />
        {' '}<label>
          As known at (India time, optional){' '}
          <input type="datetime-local" value={timeInput} onChange={(e) => setTimeInput(e.target.value)} />
        </label>
        {' '}<button type="submit">Show timeline</button>
      </form>
      {ask && <EvidenceTimelineView q={q} />}
    </Card>
  )
}
