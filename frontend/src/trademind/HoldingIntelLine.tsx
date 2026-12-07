// #390 S6-B: one compact line per held or tracked stock, read from the shared stock intelligence collection.
// Broker data (shares, price, profit) is never touched here. The line does not depend on holding the stock.
// ONE collection request per 200 symbols serves a whole screen: the read is asked for exactly these symbols and rows
// are matched by the stock's symbol on the last closed session. Owner-only today: a 403 (or any failure) shows nothing and the old view stays as it was.

import { useQuery } from '@tanstack/react-query'

import { api } from '../api/client'
import type { IntelHorizon, IntelRecord, StockIntelligenceRow } from '../api/stockIntelligence'
import { EVIDENCE_TEXT, horizonTitle, INTEL_HORIZONS, recordBadge } from './intelLabels'

const CHUNK = 200 // the read's own maximum number of symbols per request

export type HeldIntel = {
  /** True once the read answered; false while loading or when it is not available to this viewer. */
  ready: boolean
  bySymbol: Map<string, StockIntelligenceRow>
}

/** One request per 200 wanted symbols (normally exactly one), asking for those symbols only. */
export async function fetchHeldIntel(wanted: string[]): Promise<Map<string, StockIntelligenceRow>> {
  const found = new Map<string, StockIntelligenceRow>()
  for (let i = 0; i < wanted.length; i += CHUNK) {
    const chunk = wanted.slice(i, i + CHUNK)
    const res = await api.stockIntelligenceList({ symbol: chunk, limit: CHUNK })
    for (const row of res.stocks ?? []) {
      const sym = row.identity.symbol?.toUpperCase()
      if (sym && chunk.includes(sym)) found.set(sym, row)
    }
  }
  return found
}

/** One bounded read for every symbol on a screen. */
export function useHeldIntel(symbols: string[]): HeldIntel {
  const wanted = Array.from(new Set(symbols.map((s) => s.toUpperCase()))).sort()
  const q = useQuery({
    queryKey: ['stock-intel-held', wanted.join(',')],
    enabled: wanted.length > 0,
    retry: false,
    staleTime: 60_000,
    queryFn: () => fetchHeldIntel(wanted),
  })
  return { ready: q.isSuccess, bySymbol: q.data ?? new Map() }
}

function lineFor(h: IntelHorizon, row: StockIntelligenceRow) {
  const d = row.horizons[String(h) as '5' | '10' | '15']
  const r: IntelRecord | null | undefined = d?.latest
  if (!d || d.status === 'no_record' || !r) return { h, text: 'No record yet' }
  const parts = [
    r.session_date,
    r.actionable && r.decision && !r.decision_hidden ? r.decision : null,
    EVIDENCE_TEXT[r.evidence_status] ?? null,
    recordBadge(r),
  ].filter(Boolean)
  return { h, text: parts.join(' · ') }
}

export default function HoldingIntelLine({ symbol, intel }: { symbol: string; intel: HeldIntel }) {
  if (!intel.ready) return null
  const row = intel.bySymbol.get(symbol.toUpperCase())
  if (!row) {
    return (
      <div className="tm-dim" style={{ fontSize: '0.75rem', marginTop: 2 }} data-testid={`intel-${symbol}`}>
        Not linked to the stock record yet
      </div>
    )
  }
  return (
    <div className="tm-dim" style={{ fontSize: '0.75rem', marginTop: 2 }} data-testid={`intel-${symbol}`}>
      {INTEL_HORIZONS.filter((h) => row.horizons[String(h) as '5' | '10' | '15'] !== undefined).map((h) => {
        const l = lineFor(h, row)
        return (
          <div key={h} data-testid={`intel-${symbol}-${h}`}>
            <b>{horizonTitle(h)}:</b> {l.text}
          </div>
        )
      })}
      <div>Research, not advice</div>
    </div>
  )
}
