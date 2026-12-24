// Owner-only placeholders for company research (V2-M06-T06): filings, results, key numbers and news, shown with
// made-up sample facts so the layout, sources, dates and "not recorded" states can be seen before any real source
// is licensed. Anyone else sees nothing extra here: the tab keeps its "Not available" and "Coming soon" blocks.

import { useQuery } from '@tanstack/react-query'

import { api } from '../api/client'
import type { CompanyResearchSample as Sample } from '../api/types'
import { usePlan } from '../lib/plan'
import { shortDate } from './CompanyTab'
import { isNotAvailable } from './intelLabels'

type Section = Sample['sections'][number]

function SectionCard({ s }: { s: Section }) {
  return (
    <section className="sp-card sp-card-flat sp-stack" aria-label={`Sample: ${s.title}`} data-testid={`research-${s.id}`} data-state={s.state}>
      <span className="sp-label">Sample · made-up</span>
      <b>{s.title}</b>
      {s.state === 'out_of_date' && <b className="sp-neg">Out of date</b>}
      {s.state === 'not_recorded' && <b>Not recorded</b>}
      {s.note && <span className="sp-small">{s.note}</span>}
      {s.facts.length > 0 && (
        <ul className="sp-stack" style={{ margin: 0, padding: 0, listStyle: 'none', gap: 10 }}>
          {s.facts.map((f) => (
            <li key={f.id} data-testid="research-fact">
              {f.text}
              <div className="sp-small">
                Source: {f.source_name} · published {shortDate(f.published_at)} · collected {shortDate(f.collected_at)}
              </div>
              <div className="sp-small">{f.permission}</div>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

export function CompanyResearchSample() {
  const { canManage } = usePlan()
  const q = useQuery({
    queryKey: ['company-research-sample'],
    queryFn: api.companyResearchSample,
    enabled: canManage,
    retry: false,
  })
  if (!canManage || isNotAvailable(q.error)) return null
  return (
    <div className="sp-stack" data-testid="company-research">
      <h3 className="sp-h3">Preview with made-up data: how these sections will look</h3>
      {q.isError ? (
        <p className="sp-small" data-testid="research-error">The sample could not be loaded right now.</p>
      ) : !q.data ? (
        <p className="sp-small">Loading…</p>
      ) : (
        <>
          <p className="sp-small" data-testid="research-notice">
            <b>{q.data.notice}</b> Only you (the owner) can see this.
          </p>
          <div className="sp-grid3">
            {q.data.sections.map((s) => (
              <SectionCard key={s.id} s={s} />
            ))}
          </div>
        </>
      )}
    </div>
  )
}
