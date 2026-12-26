// Past test runs (V2-M05-T05): for each past validation run, how it was run, what was missing, what went wrong and its
// limits, each with the file it was read from. Owner only, read only: it shows stored records and runs nothing.
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'

import { api } from '../../api/client'
import { Card } from '../ui'
import { QueryState } from '../PageState'
import { gapText, headline, NOT_FOUND, NOTHING_FOUND, periodText, type RunItem, type ValidationRun } from '../validationRuns'
import { ObservatoryBoundary } from './ObservatoryBoundary'

export default function ValidationRuns() {
  return <ObservatoryBoundary title="Past test runs"><ValidationRunsPage /></ObservatoryBoundary>
}

export function ValidationRunsPage() {
  const q = useQuery({ queryKey: ['validation-runs'], queryFn: api.obsValidationRuns })
  return (
    <div className="tm-page" data-testid="validation-runs">
      <Card title="Past test runs" sub="Owner only · Read only · A record of past tests, not advice">
        <p><Link className="tm-link" to="/trademind/evidence-index">Back to the Evidence index</Link></p>
        <QueryState q={q} what="the past test runs" notFound="No past test runs are stored yet.">
          {(data) => (
            <>
              <h3 data-testid="runs-answer">{headline(data.counts)}</h3>
              <p data-testid="runs-gaps">{gapText(data.counts)}</p>
              <p className="tm-note">Open a run to see its record. Quoted words are as the report wrote them.</p>
              {data.runs.map((r) => <Run key={r.id} run={r} />)}
              <ul className="tm-note" data-testid="runs-limits">
                {data.limits.map((l) => <li key={l}>{l}</li>)}
              </ul>
            </>
          )}
        </QueryState>
      </Card>
    </div>
  )
}

function Run({ run }: { run: ValidationRun }) {
  return (
    <details data-testid={`run-${run.id}`} style={{ marginBottom: '0.75rem', overflowWrap: 'anywhere' }}>
      <summary>
        <strong>{run.title}</strong> <span className="tm-dim">· {periodText(run)}</span>
      </summary>
      {run.state !== 'ok' ? (
        <p className="tm-warn" data-state={run.state}>{run.note}</p>
      ) : (
        <>
          {run.reviewed_verdict && (
            <p><Link className="tm-link" to="/trademind/evidence-index">The reviewed verdict for this run is on the Evidence index.</Link></p>
          )}
          <h4>How it was run</h4>
          <dl>
            {run.lineage.map((f, n) => (
              <div key={`${f.id}-${n}`} data-testid={`fact-${f.id}`} style={{ marginBottom: '0.5rem' }}>
                <dt className="tm-dim">{f.label}</dt>
                <dd className={f.problem ? 'tm-warn' : undefined} style={{ margin: 0 }}>
                  {f.value ?? NOT_FOUND}
                  {f.source && <div className="tm-note tm-dim">From {f.source}</div>}
                </dd>
              </div>
            ))}
          </dl>
          <Items id="missing" title="Missing inputs" items={run.missing} />
          <Items id="errors" title="Errors and problems" items={run.errors} />
          <Items id="limitations" title="Limitations" items={run.limitations} />
          {run.checks.length > 0 && <Items id="checks" title="Checks that found no problem" items={run.checks} />}
        </>
      )}
      <p className="tm-note tm-dim">Report file: {run.report}</p>
    </details>
  )
}

function Items({ id, title, items }: { id: string; title: string; items: RunItem[] }) {
  return (
    <section data-testid={`run-${id}`}>
      <h4>{title}</h4>
      {items.length === 0 ? (
        <p className="tm-dim">{NOTHING_FOUND}</p>
      ) : (
        <ul>
          {items.map((i, n) => (
            <li key={`${n}-${i.source}`} className={i.problem ? 'tm-warn' : undefined}>
              {i.text}
              <div className="tm-note tm-dim">From {i.source}</div>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
