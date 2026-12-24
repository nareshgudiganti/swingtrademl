// #308: "How this score was made", on the Stock page, beside (not inside) the stock intelligence panel. Display only,
// from the saved stock-intelligence read: model name and version, when it was saved, the rounding, what the number is
// not, and where evidence is missing. Factor-by-factor contributions are listed ONLY if the saved prediction carries
// them; today it does not, and the box says so rather than inventing any.

import { useQuery } from '@tanstack/react-query'

import type { IntelHorizon, IntelRecord, StockIntelligenceDetail } from '../api/stockIntelligence'
import { fetchIntelDetail } from './StockIntelPanel'
import { EVIDENCE_TEXT, INTEL_HORIZONS, horizonTitle, istStamp } from './intelLabels'
import { SCORE_NOTE, scorePoints } from './scoreText'

export type Contribution = { name: string; value: number }

/** Contributions the saved record actually carries (`contributions: [{name, value}]`), else null. Never made up. */
export function savedContributions(r: IntelRecord): Contribution[] | null {
  const c = (r as { contributions?: unknown }).contributions
  if (!Array.isArray(c)) return null
  const out = c.filter(
    (x): x is Contribution => !!x && typeof (x as Contribution).name === 'string' && Number.isFinite((x as Contribution).value),
  )
  return out.length ? out : null
}

export function explainLines(r: IntelRecord): string[] {
  const lines: string[] = []
  const pts = scorePoints(r.score)
  lines.push(
    pts == null
      ? 'No score was saved for this prediction.'
      : `Score ${pts} out of 100: ${SCORE_NOTE}.`,
  )
  if (pts != null && r.score != null) lines.push(`Rounding: the saved value ${r.score} is shown to the nearest whole point.`)
  const m = r.model
  const named = [m.name, m.version].filter(Boolean).join(' ')
  lines.push(named ? `Model: ${named}.` : 'Model: not recorded.')
  const when = r.provenance.scored_at ? `Saved ${istStamp(r.provenance.scored_at)}` : 'Saved: time not recorded'
  lines.push(`${when}, for the trading day ${r.session_date}${r.input_cutoff ? `, using prices up to ${r.input_cutoff}` : ''}.`)
  lines.push(
    r.evidence_status === 'missing' || r.evidence_status === 'insufficient'
      ? `Evidence missing: ${EVIDENCE_TEXT[r.evidence_status]}${r.evidence_reason ? ` (${r.evidence_reason})` : ''}.`
      : `Evidence: ${EVIDENCE_TEXT[r.evidence_status]}.`,
  )
  if (r.research_note) lines.push(r.research_note)
  const c = savedContributions(r)
  lines.push(
    c
      ? `What moved it: ${c.map((x) => `${x.name} ${x.value > 0 ? '+' : ''}${x.value}`).join(', ')}.`
      : 'What moved it: a factor-by-factor breakdown was not saved with this prediction.',
  )
  return lines
}

export function ScoreExplainView({ detail }: { detail: StockIntelligenceDetail }) {
  return (
    <div className="tm-card" style={{ marginTop: '0.9rem', padding: '0.9rem' }} data-testid="score-explain">
      <h3 style={{ marginTop: 0 }}>How this score was made</h3>
      {INTEL_HORIZONS.map((h: IntelHorizon) => {
        const d = detail.horizons[String(h) as '5']
        if (!d) return null
        const r = d.latest
        return (
          <section key={h} data-testid={`score-explain-h${h}`} style={{ margin: '0.5rem 0' }}>
            <h4 style={{ margin: 0 }}>{horizonTitle(h)}</h4>
            {!r ? (
              <p className="tm-dim">No saved {horizonTitle(h)} prediction for this stock.</p>
            ) : (
              <ul style={{ margin: '0.2rem 0', paddingLeft: '1.1rem' }}>
                {explainLines(r).map((l) => (
                  <li key={l}>{l}</li>
                ))}
              </ul>
            )}
          </section>
        )
      })}
    </div>
  )
}

/** Renders nothing when the read is not available to this account (it is owner-only today). */
export function ScoreExplainBox({ symbol, securityId }: { symbol: string; securityId?: number | null }) {
  const q = useQuery({
    queryKey: ['stockIntelDetail', symbol.toUpperCase()],
    queryFn: () => fetchIntelDetail(symbol, securityId),
    enabled: !!symbol,
    retry: false,
    staleTime: 60_000,
  })
  const res = q.data
  if (!res || res.state === 'unavailable') return null
  return <ScoreExplainView detail={res.data} />
}
