// #390 S6-B: Reports card, "Finished research results". The shared stock intelligence read already worked out which
// recorded answers have finished (lifecycle "completed"); this only lists them, one block per horizon. Horizons and
// model definitions are never mixed: each block reads its own horizon's latest record. Research, not advice.
// Owner-only today: a 403 (or any failure) shows nothing. While the blind trial is sealed, no return figure is shown.

import { useQuery } from '@tanstack/react-query'

import { api } from '../api/client'
import type { IntelHorizon, IntelRecord } from '../api/stockIntelligence'
import { Card } from './ui'
import StockLink from './StockLink'
import { EVIDENCE_TEXT, horizonTitle, INTEL_HORIZONS, isNotAvailable, LIFECYCLE_TEXT, recordBadge } from './intelLabels'

const SHOW = 10
const RESULT_TEXT: Record<string, string> = {
  target: 'Reached the target',
  stop: 'Hit the stop',
  timeout: 'Time ran out',
}

/** `securityId` identifies the stock; `linkSymbol` is the symbol valid today, which the stock page resolves. */
type Finished = { securityId: number | null; symbol: string; linkSymbol: string; brain: string | null; rec: IntelRecord }

export default function ResearchOutcomes({ sealed = false }: { sealed?: boolean }) {
  const q = useQuery({
    queryKey: ['stock-intel-finished'],
    retry: false,
    staleTime: 60_000,
    queryFn: () => api.stockIntelligenceList({ state: 'completed', limit: 200 }),
  })
  if (!q.data || (q.isError && isNotAvailable(q.error))) return null

  const by = new Map<number, Finished[]>(INTEL_HORIZONS.map((h) => [h, []]))
  for (const s of q.data.stocks) {
    for (const h of INTEL_HORIZONS) {
      const d = s.horizons[String(h) as '5' | '10' | '15']
      const rec = d?.latest
      if (!d || !rec || rec.lifecycle?.state !== 'completed') continue
      const brain = d.brain_latest?.outcome ? d.brain_latest.label : null
      const linkSymbol = s.identity.current_symbol ?? s.identity.symbol ?? ''
      by.get(h)?.push({ securityId: s.identity.security_id, symbol: s.identity.symbol ?? '', linkSymbol, brain, rec })
    }
  }

  return (
    <Card
      title="Finished research results"
      sub="What happened to past recorded answers, one horizon at a time. Research, not advice."
    >
      <div data-testid="research-outcomes">
        {INTEL_HORIZONS.map((h: IntelHorizon) => {
          const list = by.get(h) ?? []
          return (
          <section key={h} data-testid={`research-outcomes-${h}`} style={{ marginBottom: '0.8rem' }}>
            <h4>{horizonTitle(h)} results</h4>
            {list.length === 0 ? (
              <p className="tm-dim">Nothing has finished yet.</p>
            ) : (
              <>
                <p className="tm-dim">{list.length} finished</p>
                <div className="tm-table-wrap" tabIndex={0} role="region" aria-label={`${horizonTitle(h)} finished results, scroll sideways`}>
                  <table className="tm-table">
                    <thead>
                      <tr>
                        <th>Stock</th>
                        <th>Recorded</th>
                        <th>Result</th>
                        <th>Proof behind it</th>
                        <th>Kind</th>
                      </tr>
                    </thead>
                    <tbody>
                      {list.slice(0, SHOW).map((f) => {
                        const lc = f.rec.lifecycle
                        const result = lc?.exit_reason ? (RESULT_TEXT[lc.exit_reason] ?? lc.exit_reason) : LIFECYCLE_TEXT.completed
                        const ret = !sealed && typeof lc?.gross_return === 'number' ? ` (${(lc.gross_return * 100).toFixed(1)}%)` : ''
                        return (
                          <tr key={`${f.securityId ?? f.symbol}-${f.rec.session_date}`}>
                            <td><StockLink symbol={f.linkSymbol} withScore={false} /></td>
                            <td>{f.rec.session_date}</td>
                            <td>{result}{ret}{f.brain && <div className="tm-dim">Brain: {f.brain}</div>}</td>
                            <td>{EVIDENCE_TEXT[f.rec.evidence_status]}</td>
                            <td>{recordBadge(f.rec)}</td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
                {list.slice(0, SHOW).some((f) => f.rec.research_note) && (
                  <p className="tm-dim">Proof column: {list.find((f) => f.rec.research_note)?.rec.research_note}</p>
                )}
              </>
            )}
          </section>
          )
        })}
      </div>
    </Card>
  )
}
