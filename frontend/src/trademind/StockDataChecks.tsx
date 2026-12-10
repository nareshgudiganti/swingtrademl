// Owner stock profile, item 7: two read-only checks beside the model readings, both as of the same trading day as
// the profile. Display only: nothing here changes a decision (the brain makes its own). A part the server could not
// read says "not available"; it is never shown as fine.

import type { IntelDataChecks, IntelDataQuality, IntelEligibility } from '../api/stockIntelligence'

const PART_LABEL: Record<string, string> = {
  freshness: 'Prices are up to date',
  completeness: 'Enough price history',
  plausibility: 'Prices look real',
  consistency: "Each day's prices fit together",
  corporate_action_integrity: 'Big price jumps are explained',
}

const NOT_AVAILABLE = 'Not available.'

const shortDate = (iso: string) =>
  new Date(`${iso}T00:00:00`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })

function QualityLines({ q }: { q: IntelDataQuality | null | undefined }) {
  if (!q) return <p className="tm-dim" data-testid="dq-na">Price data quality: {NOT_AVAILABLE}</p>
  return (
    <div data-testid="dq">
      <p style={{ margin: '0.2rem 0' }}>
        Price data quality: {Math.round(q.score * 100)} out of 100
        {q.fresh ? '' : ' (the prices are not trusted today)'}
      </p>
      <ul style={{ margin: '0.2rem 0', paddingLeft: '1.1rem' }}>
        {q.components.map((c) => (
          <li key={c.name} data-testid={`dq-${c.name}`}>
            <strong>{c.ok ? 'OK' : 'Problem'}</strong> · {PART_LABEL[c.name] ?? c.name}
            <span className="tm-dim"> — {c.reason}</span>
          </li>
        ))}
      </ul>
    </div>
  )
}

function EligibilityLines({ e }: { e: IntelEligibility | null | undefined }) {
  if (!e) return <p className="tm-dim" data-testid="elig-na">Would the brain consider it: {NOT_AVAILABLE}</p>
  if (e.status === 'eligible')
    return (
      <p style={{ margin: '0.2rem 0' }} data-testid="elig">
        The brain would consider this stock for a new idea.
      </p>
    )
  if (e.status === 'not_followed')
    return (
      <p style={{ margin: '0.2rem 0' }} data-testid="elig">
        The brain does not look at this stock. <span className="tm-dim">{e.details.join(' ')}</span>
      </p>
    )
  return (
    <div data-testid="elig">
      <p style={{ margin: '0.2rem 0' }}>The brain would not consider this stock for a new idea:</p>
      <ul style={{ margin: '0.2rem 0', paddingLeft: '1.1rem' }}>
        {e.reasons.map((r) => (
          <li key={r.code}>{r.text}</li>
        ))}
      </ul>
      {e.details.length > 0 && <p className="tm-dim" style={{ margin: '0.2rem 0' }}>{e.details.join(' ')}</p>}
    </div>
  )
}

/** The owner's data checks. `checks` undefined/null = an older server that does not send them: both say "not available". */
export function StockDataChecks({ checks }: { checks: IntelDataChecks | null | undefined }) {
  return (
    <section data-testid="intel-data-checks" style={{ margin: '0.7rem 0' }}>
      <h4 style={{ margin: 0 }}>
        Data checks{checks?.session ? ` (trading day ${shortDate(checks.session)})` : ''}
      </h4>
      <QualityLines q={checks?.data_quality} />
      <EligibilityLines e={checks?.eligibility} />
      <p className="tm-dim" style={{ margin: '0.2rem 0' }}>
        For information only. The brain makes its own decisions from its own checks.
      </p>
    </section>
  )
}
