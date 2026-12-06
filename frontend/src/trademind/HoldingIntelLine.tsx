// #390 S6-B: one compact line per held or tracked stock, read from the shared stock intelligence collection.
// Broker data (shares, price, profit) is never touched here. The line does not depend on holding the stock.
// ONE collection request (a few pages at most) serves a whole screen: rows are matched by the stock's symbol on
// the last closed session. Owner-only today: a 403 (or any failure) shows nothing and the old view stays as it was.

import { useQuery } from '@tanstack/react-query'

import { api } from '../api/client'
import type { IntelHorizon, IntelRecord, StockIntelligenceRow } from '../api/stockIntelligence'
import { EVIDENCE_TEXT, horizonTitle, INTEL_HORIZONS, recordBadge } from './intelLabels'

const PAGE = 200
const MAX_PAGES = 3

export type HeldIntel = {
  /** True once the read answered; false while loading or when it is not available to this viewer. */
  ready: boolean
  bySymbol: Map<string, StockIntelligenceRow>
}

/** At most MAX_PAGES requests in all, stopping early once every wanted symbol is found. */
export async function fetchHeldIntel(wanted: string[]): Promise<Map<string, StockIntelligenceRow>> {
  const found = new Map<string, StockIntelligenceRow>()
  let offset: number | null = 0
  for (let page = 0; page < MAX_PAGES && offset != null; page++) {
    const res = await api.stockIntelligenceList({ limit: PAGE, offset })
    for (const row of res.stocks ?? []) {
      const sym = row.identity.symbol?.toUpperCase()
      if (sym && wanted.includes(sym)) found.set(sym, row)
    }
    if (found.size >= wanted.length) break
    offset = res.next_offset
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
