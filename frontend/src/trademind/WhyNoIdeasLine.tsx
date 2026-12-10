// INT-11: the "why no ideas" line on Today. Owner only (the server answers 403 to anyone else): then, or when the
// read fails, the screen keeps the line it already has (`fallback`). Display only.

import { useQuery } from '@tanstack/react-query'
import type { ReactNode } from 'react'

import { api } from '../api/client'
import { blockedToday, istDay, whyNoIdeasLine, type BlockedToday } from './blockedToday'

export function WhyNoIdeasView({ b }: { b: BlockedToday }) {
  return (
    <div data-testid="why-no-ideas">
      <p style={{ margin: 0 }}>
        <b>{whyNoIdeasLine(b)}</b>
      </p>
      <details data-testid="why-no-ideas-details">
        <summary>See why</summary>
        <ul style={{ margin: '0.3rem 0', paddingLeft: '1.1rem' }}>
          {b.rules.map((r) => (
            <li key={r.key}>
              {r.count} of {b.total}: {r.words}.{r.example ? <span className="tm-dim"> {r.example}</span> : null}
            </li>
          ))}
        </ul>
      </details>
    </div>
  )
}

/** `enabled` is true only when the screen already knows every tradeable idea was blocked, so no other day asks. */
export function WhyNoIdeas({ asOf, enabled, fallback }: { asOf: string; enabled: boolean; fallback: ReactNode }) {
  const q = useQuery({
    queryKey: ['brainBlockedIdeas'],
    queryFn: () => api.brainBlockedIdeas(3),
    enabled,
    retry: false,
    staleTime: 60_000,
  })
  const b = blockedToday(q.data, istDay(asOf))
  return b ? <WhyNoIdeasView b={b} /> : <>{fallback}</>
}
