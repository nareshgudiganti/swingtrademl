// Research journal (V2-M05-T02): notes and data limitations from past research, each with its sources. Owner only,
// read only: the records are kept in code and there is nothing to add or edit here.
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'

import { api } from '../../api/client'
import { Card } from '../ui'
import { QueryState } from '../PageState'
import { coverText, failedText, groups, headline, validityText, type JournalEntry } from '../researchJournal'
import { ObservatoryBoundary } from './ObservatoryBoundary'

export default function ResearchJournal() {
  return <ObservatoryBoundary title="Research journal"><ResearchJournalPage /></ObservatoryBoundary>
}

export function ResearchJournalPage() {
  const q = useQuery({ queryKey: ['research-journal'], queryFn: api.obsResearchJournal })
  return (
    <div className="tm-page" data-testid="research-journal">
      <Card title="Research journal" sub="Owner only · Read only · Notes, not advice">
        <p><Link className="tm-link" to="/trademind/evidence-index">Evidence index: what the research has proved and stored</Link></p>
        <QueryState q={q} what="the research journal" notFound="No research journal is stored yet.">
          {(data) => (
            <>
              {data.state === 'not_recorded' ? (
                <p className="tm-dim" data-state="not-recorded">{data.note || 'Not recorded'}</p>
              ) : (
                <>
                  <h3 data-testid="journal-answer">{headline(data.counts)}</h3>
                  {data.counts.invalid > 0 && (
                    <p className="tm-warn" role="alert" data-testid="journal-failed">{failedText(data.counts.invalid)}</p>
                  )}
                  {groups(data.entries).map((g) => (
                    <section key={g.id} data-testid={`journal-${g.id}`}>
                      <h3>{g.title}</h3>
                      {g.items.map((e, n) => <Note key={`${e.id}-${n}`} entry={e} />)}
                    </section>
                  ))}
                </>
              )}
              <ul className="tm-note" data-testid="journal-limits">
                {data.limits.map((l) => <li key={l}>{l}</li>)}
              </ul>
            </>
          )}
        </QueryState>
      </Card>
    </div>
  )
}

function Note({ entry }: { entry: JournalEntry }) {
  return (
    <article data-testid="journal-note" style={{ marginBottom: '1.25rem', overflowWrap: 'anywhere' }}>
      <p>{entry.text || 'The text is missing.'}</p>
      {!entry.valid && (
        <ul className="tm-warn">
          {entry.problems.map((p) => <li key={p}>{p}</li>)}
        </ul>
      )}
      {!entry.withheld && <p className="tm-dim">{coverText(entry)}</p>}
      <p className="tm-note">{entry.id ? `${entry.id} · ` : ''}{validityText(entry)}</p>
      {entry.sources.length > 0 && (
        <details>
          <summary>Where this comes from</summary>
          {entry.sources.map((s, n) => (
            <blockquote key={`${s.path}-${n}`} className="tm-note">
              “{s.quote}”
              <div className="tm-dim">{s.path}</div>
            </blockquote>
          ))}
        </details>
      )}
    </article>
  )
}
