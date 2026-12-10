// #308: "How this score was made" on the Stock page. Display only, from the SAME saved record the horizon panel reads
// (same query key, so no extra request): the stored number and how it is rounded, which model and version made it and
// when, what kind of number it is, whether proof exists, and the decision/risk answer shown as a separate line from the
// score. Factor contributions are not served for a saved prediction, so the box says so instead of showing any.
// Owner-only today (members get 403): then nothing is shown.

import { useQuery } from '@tanstack/react-query'

import type { IntelRecord } from '../api/stockIntelligence'
import { EVIDENCE_TEXT, horizonTitle, INTEL_HORIZONS, provenanceLines } from './intelLabels'
import { fetchIntelDetail } from './StockIntelPanel'
import { scorePoints } from './scoreText'

/** The lines for one saved record. Pure: every line is the stored value or says it is not recorded. */
export function howScoreLines(r: IntelRecord): string[] {
  const pts = scorePoints(r.score)
  const lines: string[] = []
  lines.push(
    r.score == null || pts == null
      ? 'Score: none was saved for this day.'
      : `Saved value ${r.score.toFixed(4)} (0 to 1), shown as ${pts} out of 100 (multiplied by 100, rounded to a whole number).`,
  )
  lines.push('It is a ranking number, not a chance of profit.')
  lines.push(...provenanceLines(r))
  lines.push(
    r.evidence_status === 'available'
      ? `Proof: ${EVIDENCE_TEXT.available}.`
      : `Proof: ${EVIDENCE_TEXT[r.evidence_status]}${r.evidence_reason ? ` (${r.evidence_reason})` : ''}. Evidence is missing, so treat this as research.`,
  )
  lines.push(
    r.decision_hidden
      ? 'Decision and safety checks (a separate step from the score): not shown to this account.'
      : `Decision and safety checks (a separate step from the score): ${r.decision ?? 'none recorded'}${r.reason ? `. ${r.reason}` : ''}`,
  )
  lines.push('What each input added to the score: not available (the server does not send it for saved scores).')
  return lines
}

export function HowScoreMadeView({ records }: { records: { h: number; r: IntelRecord }[] }) {
  if (records.length === 0) return null
  return (
    <div className="tm-card" style={{ marginTop: '0.9rem', padding: '0.9rem' }} data-testid="how-score-made">
      <h3 style={{ marginTop: 0 }}>How this score was made</h3>
      {records.map(({ h, r }) => (
        <section key={h} data-testid={`how-score-${h}`} style={{ margin: '0.6rem 0' }}>
          <h4 style={{ margin: 0 }}>{horizonTitle(h)} score</h4>
          <ul className="tm-dim" style={{ margin: '0.2rem 0', paddingLeft: '1.1rem' }}>
            {howScoreLines(r).map((l) => (
              <li key={l}>{l}</li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  )
}

export default function HowScoreMade({ symbol }: { symbol: string }) {
  const q = useQuery({
    queryKey: ['stockIntelDetail', symbol.toUpperCase()],
    queryFn: () => fetchIntelDetail(symbol),
    enabled: !!symbol,
    retry: false,
    staleTime: 60_000,
  })
  const res = q.data
  if (!res || res.state === 'unavailable') return null
  const records = INTEL_HORIZONS.flatMap((h) => {
    const d = res.data.horizons[String(h) as '5']
    return d?.latest ? [{ h, r: d.latest }] : []
  })
  return <HowScoreMadeView records={records} />
}
