// Observatory: per-stock "evidence trace" (#390 S5). Shows what the shared stock intelligence read returned, per
// horizon, and nothing else: no recalculation here, only formatting. Owner-only today: a 403 hides the section.
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'

import { api } from '../api/client'
import type {
  IntelBrainAssessment, IntelHorizonDetail, IntelRecord, IntelScore, StockIntelligenceDetail,
} from '../api/stockIntelligence'
import { Card } from './ui'
import { EVIDENCE_TEXT, INTEL_HORIZONS, LIFECYCLE_TEXT, horizonTitle, isNotAvailable, recordBadge } from './intelLabels'

export interface TraceQuery {
  data?: StockIntelligenceDetail | null
  error?: unknown
  isLoading?: boolean
}

const dash = (v: unknown) => (v === null || v === undefined || v === '' ? '—' : String(v))
const pct = (x: number | null | undefined) => (x === null || x === undefined ? '—' : `${(x * 100).toFixed(2)}%`)
const modelText = (m: { id: number | null; name: string | null; version: string | null }) =>
  `${dash(m.name)} (model ${dash(m.id)}, version ${dash(m.version)})`

function Provenance({ p }: { p: { table: string; id: number; [k: string]: unknown } }) {
  const extra = Object.entries(p).filter(([k]) => k !== 'table' && k !== 'id')
  return (
    <>
      {p.table} #{p.id}
      {extra.map(([k, v]) => <span key={k}> · {k.replace(/_/g, ' ')}: {dash(v)}</span>)}
    </>
  )
}

function RecordRow({ r }: { r: IntelRecord }) {
  const lc = r.lifecycle
  return (
    <div data-testid="trace-record" data-record-id={r.provenance.id}>
      <p>
        <b>{r.session_date}</b> · scan {dash(r.scan_key)} · record <Provenance p={r.provenance} /> · revision {r.revision}
        {r.revision > 1 ? ' (revised)' : ' (not revised)'}
      </p>
      <p className="tm-dim">
        {horizonTitle(r.horizon_days)} · {modelText(r.model)} · inputs cut off {dash(r.input_cutoff)} · policy {dash(r.policy_code)}
      </p>
      <p>
        {recordBadge(r)} · {EVIDENCE_TEXT[r.evidence_status]}
        {r.evidence_reason ? ` — ${r.evidence_reason}` : ''}
        {r.actionable && !r.stale && r.decision ? ` · ${r.decision}` : ''}
      </p>
      {r.research_note && <p className="tm-dim">{r.research_note}</p>}
      {r.decision_hidden && <p className="tm-dim">The model's answer is not shown because it is not proven.</p>}
      {lc && (
        <p data-testid="trace-lifecycle">
          Outcome check: {LIFECYCLE_TEXT[lc.state]} · due {dash(lc.due_session)} · {lc.sessions_elapsed} trading day(s) passed
          {lc.exit_reason ? ` · ended: ${lc.exit_reason} on ${dash(lc.exit_session)}` : ''}
          {lc.gross_return != null ? ` · result before costs ${pct(lc.gross_return)}` : ''}
          {lc.note ? ` — ${lc.note}` : ''}
        </p>
      )}
    </div>
  )
}

function ScoreRow({ s }: { s: IntelScore }) {
  return (
    <p data-testid="trace-score" className="tm-dim">
      {s.session_date} · <Provenance p={s.provenance} /> · revision {s.revision}{s.revision > 1 ? ' (revised)' : ''} · {s.status}
      {' · '}{modelText(s.model)} · {s.label}
    </p>
  )
}

export function BrainRow({ b }: { b: IntelBrainAssessment }) {
  return (
    <p data-testid="trace-brain">
      {dash(b.session_date)} · <Provenance p={b.provenance} /> · {modelText(b.model)} · {EVIDENCE_TEXT[b.evidence_status]}
      {' · '}recorded: {dash(b.word ?? b.state)} · {b.label}
      {b.stale ? ` · ${recordBadge({ actionable: false, research_only: true, evidence_status: b.evidence_status, stale: true, session_date: b.session_date ?? undefined })}` : ''}
      {b.research_note ? ` · ${b.research_note}` : ''}
    </p>
  )
}

function HorizonBlock({ h, d }: { h: number; d: IntelHorizonDetail | undefined }) {
  if (!d) return <div data-testid="trace-horizon" data-horizon={h}><h4>{horizonTitle(h)}</h4><p className="tm-dim">Not returned for this horizon.</p></div>
  const brainShown = d.brain_latest ? [d.brain_latest, ...(d.brain_history ?? []).filter((x) => x.provenance.id !== d.brain_latest?.provenance.id)] : (d.brain_history ?? [])
  return (
    <div data-testid="trace-horizon" data-horizon={h}>
      <h4>{horizonTitle(h)}{d.research_only ? ' · research only' : ''}</h4>
      {d.status === 'no_record' || !d.latest ? (
        <p data-testid="trace-no-record">No record for this stock at this horizon{d.note ? `: ${d.note}` : '.'}</p>
      ) : (
        <>
          <RecordRow r={d.latest} />
          {!d.latest_is_latest_session && <p className="tm-dim">This is not from the most recent session.</p>}
        </>
      )}
      {d.record_history.filter((r) => r.provenance.id !== d.latest?.provenance.id).map((r) => <RecordRow key={r.provenance.id} r={r} />)}
      {d.score_history.map((s) => <ScoreRow key={`${s.provenance.table}-${s.provenance.id}`} s={s} />)}
      {brainShown.length > 0 && <p className="tm-dim">The Brain's own assessment (owner view, not a recommendation):</p>}
      {brainShown.map((b) => <BrainRow key={b.provenance.id} b={b} />)}
      {(d.outcomes.brain ?? []).length > 0 && (
        <p className="tm-dim">Brain outcomes on record: {(d.outcomes.brain ?? []).length}</p>
      )}
      {d.truncated && <p className="tm-dim">Older history is cut off.</p>}
    </div>
  )
}

/** Pure display of one read result. A 403 renders nothing (not an error); other errors say so plainly. */
export function StockTraceView({ q }: { q: TraceQuery }) {
  if (q.error) {
    if (isNotAvailable(q.error)) return null
    return <p className="tm-neg" data-testid="trace-error">Could not load the evidence trace.</p>
  }
  if (q.isLoading || !q.data) return q.isLoading ? <p className="tm-dim">Loading…</p> : null
  const d = q.data
  return (
    <div data-testid="trace-body">
      <p>
        <b>{dash(d.identity.symbol)}</b> {d.identity.name ? `· ${d.identity.name}` : ''} · prices {d.context.state}
        {d.context.latest_bar_date ? ` (latest ${d.context.latest_bar_date})` : ''} · window {d.window.since} to {d.window.until}
      </p>
      {INTEL_HORIZONS.map((h) => <HorizonBlock key={h} h={h} d={d.horizons[String(h) as '5' | '10' | '15']} />)}
      {d.limitations.length > 0 && (
        <div data-testid="trace-limitations">
          <h4>Limits of this read</h4>
          <ul>{d.limitations.map((l, i) => <li key={i} className="tm-dim">{l}</li>)}</ul>
        </div>
      )}
    </div>
  )
}

export default function ObservatoryStockTrace() {
  const [input, setInput] = useState('')
  const [symbol, setSymbol] = useState('')
  const resolve = useQuery({
    queryKey: ['obs-trace-resolve', symbol], queryFn: () => api.stockIntelligenceResolve(symbol), enabled: !!symbol, retry: false,
  })
  const id = resolve.data?.security_id
  const detail = useQuery({
    queryKey: ['obs-trace', id], queryFn: () => api.stockIntelligence(id as number), enabled: id !== undefined, retry: false,
  })
  const hidden = isNotAvailable(resolve.error) || isNotAvailable(detail.error)
  if (hidden) return null
  const q: TraceQuery = resolve.error ? { error: resolve.error } : { data: detail.data, error: detail.error, isLoading: !!symbol && (resolve.isLoading || detail.isLoading) }
  return (
    <Card title="Evidence trace for one stock" sub="What was recorded, per horizon. Read only; nothing is recalculated here.">
      <form onSubmit={(e) => { e.preventDefault(); setSymbol(input.trim().toUpperCase()) }}>
        <input aria-label="Stock symbol" placeholder="Stock symbol, e.g. TCS" value={input} onChange={(e) => setInput(e.target.value)} />
        {' '}<button type="submit">Show trace</button>
      </form>
      {symbol && <StockTraceView q={q} />}
    </Card>
  )
}
