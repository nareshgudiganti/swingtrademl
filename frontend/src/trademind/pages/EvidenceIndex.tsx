// Evidence index (V2-M05-T01 C1): the stored research evidence in one list, in plain words. Owner only, read only.
// Three lists, each shown as stored: what has been proved, which data has been looked at, which tools hold evidence.
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'

import { api } from '../../api/client'
import { Card } from '../ui'
import { QueryState } from '../PageState'
import { orNotRecorded, SECTION_INTRO, STATUS_HEADING, skippedText, type EvidenceSection } from '../evidenceIndex'
import { ObservatoryBoundary } from './ObservatoryBoundary'

export default function EvidenceIndex() {
  return <ObservatoryBoundary title="Evidence index"><EvidenceIndexPage /></ObservatoryBoundary>
}

export function EvidenceIndexPage() {
  const q = useQuery({ queryKey: ['evidence-index'], queryFn: api.obsEvidenceIndex })
  return (
    <div className="tm-page" data-testid="evidence-index">
      <Card title="Evidence index" sub="Owner only · Read only · Nothing here runs or changes anything">
        <h3>What the research has stored</h3>
        <p>This lists the stored evidence in one place: what it is, when, what it showed and where to find it.</p>
        <p>
          <Link className="tm-link" to="/trademind/evidence-index/runs" data-testid="evidence-runs-link">Past test runs: how each was run, what was missing and its limits</Link>
        </p>
        <p>
          <Link className="tm-link" to="/trademind/research-journal">Research journal: limits of our data and what past research noticed</Link>
        </p>
        <QueryState q={q} what="the evidence index" notFound="No evidence index is stored yet.">
          {(data) => (
            <>
              {data.sections.map((s) => <Section key={s.id} section={s} />)}
              <ul className="tm-note" data-testid="evidence-limits">
                {data.limits.map((l) => <li key={l}>{l}</li>)}
              </ul>
            </>
          )}
        </QueryState>
      </Card>
    </div>
  )
}

function Section({ section }: { section: EvidenceSection }) {
  const skipped = skippedText(section.skipped_rows)
  return (
    <section data-testid={`evidence-${section.id}`}>
      <h3>{section.title}</h3>
      <p className="tm-dim">{SECTION_INTRO[section.id] ?? ''}</p>
      {section.state === 'not_recorded' ? (
        <p className="tm-dim" data-state="not-recorded">{section.note || 'Not recorded'}</p>
      ) : (
        <>
          {section.built && <p className="tm-note">Index built {section.built}.</p>}
          {skipped && <p className="tm-note" data-testid={`evidence-${section.id}-skipped`}>{skipped}</p>}
          {/* tm-table-wrap scrolls a wide table inside its own box (there is no tm-scroll style), so a phone screen
              does not scroll sideways. */}
          <div className="tm-table-wrap" tabIndex={0} role="region" aria-label="Table, scroll sideways to see more">
            <table className="tm-table">
              <thead>
                <tr><th>What it is</th><th>Date</th><th>Period of data</th><th>{STATUS_HEADING[section.id] ?? 'Status'}</th><th>Where it lives</th></tr>
              </thead>
              <tbody>
                {section.items.map((i, n) => (
                  <tr key={`${i.what}-${n}`}>
                    <td>{orNotRecorded(i.what)}{i.note && <div className="tm-note">{i.note}</div>}</td>
                    <td>{orNotRecorded(i.when)}</td>
                    <td>{orNotRecorded(i.period)}</td>
                    <td>{orNotRecorded(i.status)}</td>
                    <td>{orNotRecorded(i.where)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  )
}
