// Observatory card (V2-M02-T04 D2): for one stock and day, which stored records exist, where each came from and
// when, which saved records disagree and which checks could not be done. Owner only, read only; nothing is
// filled in, repaired or decided here. A 403 hides the card.
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'

import { api } from '../api/client'
import { Card } from './ui'
import { isNotAvailable } from './intelLabels'
import {
  contradictionText, orNotRecorded, sourceText, stateText, timeText,
  type EvidenceReportData, type EvidenceReportSource,
} from './evidenceReport'

export interface ReportQuery {
  data?: EvidenceReportData | null
  error?: unknown
  isLoading?: boolean
}

function SourceRow({ s }: { s: EvidenceReportSource }) {
  return (
    <li data-testid="evr-source" data-source={s.source} data-state={s.state}>
      <b>{sourceText(s.source)}</b>: {stateText(s.state)}
      {s.state === 'present' || s.state === 'stale' ? <> · written {timeText(s.as_of)}</> : null}
      <div className="tm-dim">{orNotRecorded(s.detail)}</div>
      {s.trace.map((t, i) => (
        <div key={i} className="tm-dim" data-testid="evr-trace">
          From {t.table} #{String(t.key ?? NOT_RECORDED_KEY)} · {timeText(t.time)} ({t.time_kind.replace(/_/g, ' ')})
        </div>
      ))}
    </li>
  )
}
const NOT_RECORDED_KEY = 'not recorded'

/** Pure display of one report. */
export function EvidenceReportView({ q }: { q: ReportQuery }) {
  if (q.error) {
    if (isNotAvailable(q.error)) return null
    return <p className="tm-neg" data-testid="evr-error">Could not load the evidence report. Nothing was changed. Try again.</p>
  }
  if (q.isLoading) return <p className="tm-dim" data-testid="evr-loading">Loading…</p>
  const d = q.data
  if (!d) return <p className="tm-dim" data-testid="evr-empty">Nothing to show yet.</p>
  return (
    <div data-testid="evr-body">
      <p className="tm-dim" data-testid="evr-basis">Day {d.session_date} · {d.basis}</p>
      {d.sources.length === 0 ? (
        <p className="tm-dim" data-testid="evr-empty">No records were listed for this stock and day.</p>
      ) : (
        <ul>{d.sources.map((s) => <SourceRow key={s.source} s={s} />)}</ul>
      )}
      <h4>Saved records that disagree</h4>
      {d.contradictions.length === 0 ? (
        <p className="tm-dim" data-testid="evr-no-contradictions">None found among the records that could be compared.</p>
      ) : (
        <ul>
          {d.contradictions.map((c, i) => (
            <li key={i} data-testid="evr-contradiction"><b>{contradictionText(c.kind)}</b>: {orNotRecorded(c.detail)}</li>
          ))}
        </ul>
      )}
      <h4>Checks that were skipped</h4>
      {d.skipped_comparisons.length === 0 ? (
        <p className="tm-dim" data-testid="evr-no-skipped">No check was skipped.</p>
      ) : (
        <>
          <p className="tm-dim">A skipped check is not a pass. It was not done, for the reason given.</p>
          <ul>{d.skipped_comparisons.map((s, i) => <li key={i} data-testid="evr-skipped">{s}</li>)}</ul>
        </>
      )}
    </div>
  )
}

export default function EvidenceReportCard() {
  const [symbolInput, setSymbolInput] = useState('')
  const [dayInput, setDayInput] = useState('')
  const [ask, setAsk] = useState<{ symbol: string; day: string } | null>(null)
  const resolve = useQuery({
    queryKey: ['evr-resolve', ask?.symbol], queryFn: () => api.stockIntelligenceResolve(ask!.symbol), enabled: !!ask, retry: false,
  })
  const id = resolve.data?.security_id
  const report = useQuery({
    queryKey: ['evr', id, ask?.day], queryFn: () => api.obsEvidenceReport(id as number, ask!.day), enabled: id !== undefined && !!ask, retry: false,
  })
  if (isNotAvailable(resolve.error) || isNotAvailable(report.error)) return null
  const unknownStock = !!resolve.error && (resolve.error as { status?: unknown }).status === 404
  const q: ReportQuery = unknownStock
    ? { data: null }
    : resolve.error ? { error: resolve.error } : { data: report.data, error: report.error, isLoading: !!ask && (resolve.isLoading || report.isLoading) }
  return (
    <Card title="Evidence report for one stock and day" sub="Which saved records exist, where they came from, and where they disagree. Read only; nothing is filled in or fixed here.">
      <form onSubmit={(e) => { e.preventDefault(); if (symbolInput.trim() && dayInput) setAsk({ symbol: symbolInput.trim().toUpperCase(), day: dayInput }) }}>
        <input aria-label="Stock symbol" placeholder="Stock symbol, e.g. TCS" value={symbolInput} onChange={(e) => setSymbolInput(e.target.value)} />
        {' '}<input aria-label="Day" type="date" value={dayInput} onChange={(e) => setDayInput(e.target.value)} />
        {' '}<button type="submit">Show report</button>
      </form>
      {unknownStock && <p className="tm-dim" data-testid="evr-unknown-stock">No stock with that symbol was found.</p>}
      {ask && !unknownStock && <EvidenceReportView q={q} />}
    </Card>
  )
}
