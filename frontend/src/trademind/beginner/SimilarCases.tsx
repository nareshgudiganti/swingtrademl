// Similar past cases for one idea (feature 3, 5-day only): existing research evidence, counts and dates only.
// Below the threshold it says "Insufficient evidence". It never calls a count proof or validation and never shows a
// count as a chance of success. Historical evidence (market history) and forward evidence (the system's own finished
// 5-day records) are shown apart. Display only.

import { formatDate } from '../../lib/format'
import { useSimilarCases, type SimilarCasesItem } from './api'

const ENDED: Record<string, string> = { target: 'reached the target', stop: 'hit the stop', time: 'ran out of time' }

const span = (r: { from: string | null; to: string | null }) =>
  r.from && r.to ? `${formatDate(r.from)} to ${formatDate(r.to)}` : 'no dates yet'

export function SimilarCasesView({ item }: { item: SimilarCasesItem | undefined }) {
  if (!item) {
    return (
      <p className="tm-dim" data-testid="similar-cases-none">
        Similar past cases were not recorded for this idea.
      </p>
    )
  }
  const h = item.historical
  const f = item.forward
  const ended = Object.entries(f.ended).map(([k, n]) => `${n} ${ENDED[k] ?? k}`)
  const model = [item.model.name, item.model.version].filter(Boolean).join(' ')
  return (
    <div data-testid="similar-cases" data-status={item.status}>
      <div className="tm-strong">Similar past cases (5-day)</div>
      <p className="tm-note" data-testid="similar-cases-headline">
        {item.status === 'insufficient' && h.similar_cases != null
          ? `${item.headline}: ${h.similar_cases} similar past cases found, ${item.min_cases} are needed before they are shown.`
          : item.headline}
      </p>
      {/* Below the threshold the cases are "not shown": the headline carries the count, nothing is listed under it. */}
      {item.recorded && item.status === 'enough_cases' && (
        <>
          <ul className="bx-reasons" data-testid="similar-cases-history">
            <li>
              Market history: {h.similar_cases} similar past cases
              {h.widened.length > 0 ? ` (matched loosely: ${h.widened.join(', ')} left out)` : ''}
              {h.situation ? `. Situation: ${h.situation}` : ''}
            </li>
            <li>
              This stock's graded 5-day past days: {h.stock_graded_days}, covering {span(h.stock_evidence_range)}
            </li>
          </ul>
          <ul className="bx-reasons" data-testid="similar-cases-forward">
            <li>
              Our own finished live 5-day records for this stock (kept apart from the history above):{' '}
              {f.finished_records}
              {ended.length > 0 ? ` (${ended.join(', ')})` : ''}, covering {span(f.range)}
            </li>
          </ul>
          <p className="bx-small" data-testid="similar-cases-model">
            Scored by {model || 'a model that was not recorded'}, 5-day horizon. {item.model.note}.
          </p>
        </>
      )}
    </div>
  )
}

/** One short line for a table row: the count and the horizon, with the full evidence one tap away. Counts only. */
export function SimilarCasesCompact({ item }: { item: SimilarCasesItem | undefined }) {
  if (!item || !item.recorded || item.status === 'not_recorded') {
    return <span className="tm-dim tmn-small" data-testid="similar-compact">Similar past cases: not recorded</span>
  }
  if (item.status === 'insufficient') {
    return <span className="tm-dim tmn-small" data-testid="similar-compact">Similar past cases: not enough to show</span>
  }
  return (
    <details className="tmn-small" data-testid="similar-compact">
      <summary style={{ cursor: 'pointer' }}>Similar past cases: {item.historical.similar_cases ?? 0} (5-day)</summary>
      <SimilarCasesView item={item} />
    </details>
  )
}

export default function SimilarCases({ runId, symbol }: { runId: string | undefined; symbol: string }) {
  const q = useSimilarCases(runId)
  if (q.isLoading) return null
  if (q.isError || !q.data) {
    return (
      <p className="tm-dim" data-testid="similar-cases-none">
        Similar past cases are not available right now.
      </p>
    )
  }
  return <SimilarCasesView item={q.data.items[symbol.toUpperCase()]} />
}
