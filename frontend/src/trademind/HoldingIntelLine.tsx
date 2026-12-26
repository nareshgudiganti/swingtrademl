// #390 S6-B: one compact line per held or tracked stock, read from the shared stock intelligence collection.
// Broker data (shares, price, profit) is never touched here. The line does not depend on holding the stock.
// ONE collection request per 200 stocks serves a whole screen: the read is asked for exactly these stocks. A holding that
// knows its permanent security_id is asked for and matched BY THAT ID (a renamed stock never depends on which symbol it
// carried on which day); a holding without one falls back to its symbol. Owner-only today: a 403 (or any failure) shows
// nothing and the old view stays as it was.

import { useQuery } from '@tanstack/react-query'

import { api } from '../api/client'
import type { IntelHorizon, IntelRecord, StockIntelligenceRow } from '../api/stockIntelligence'
import { EVIDENCE_TEXT, horizonTitle, INTEL_HORIZONS, recordBadge } from './intelLabels'

const CHUNK = 200 // the read's own maximum number of symbols per request

export type HeldIntel = {
  /** True once the read answered; false while loading or when it is not available to this viewer. */
  ready: boolean
  bySymbol: Map<string, StockIntelligenceRow>
  /** Rows by permanent security_id (what a holding that knows its id is matched by). */
  byId?: Map<number, StockIntelligenceRow>
}

/** A held or tracked stock: its screen symbol and, when known, its permanent id. */
export type HeldRef = { symbol: string; securityId?: number | null }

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

/** The same read for stocks that may carry a permanent id: those with one are asked for by id, the rest by symbol. */
export async function fetchHeldIntelRefs(refs: HeldRef[]): Promise<{ bySymbol: Map<string, StockIntelligenceRow>; byId: Map<number, StockIntelligenceRow> }> {
  const ids = Array.from(new Set(refs.map((r) => r.securityId).filter((n): n is number => typeof n === 'number'))).sort((a, b) => a - b)
  const symbols = Array.from(new Set(refs.filter((r) => r.securityId == null).map((r) => r.symbol.toUpperCase()))).sort()
  const bySymbol = new Map<string, StockIntelligenceRow>()
  const byId = new Map<number, StockIntelligenceRow>()
  const total = Math.max(ids.length, symbols.length)
  for (let i = 0; i < total; i += CHUNK) {
    const idChunk = ids.slice(i, i + CHUNK)
    const symChunk = symbols.slice(i, i + CHUNK)
    const res = await api.stockIntelligenceList({
      ...(symChunk.length ? { symbol: symChunk } : {}),
      ...(idChunk.length ? { securityId: idChunk } : {}),
      limit: CHUNK,
    })
    for (const row of res.stocks ?? []) {
      if (typeof row.identity.security_id === 'number') byId.set(row.identity.security_id, row)
      const sym = row.identity.symbol?.toUpperCase()
      if (sym && symChunk.includes(sym)) bySymbol.set(sym, row)
    }
  }
  return { bySymbol, byId }
}

/** One bounded read for every stock on a screen. Plain symbols still work; pass { symbol, securityId } to match by id. */
export function useHeldIntel(items: Array<string | HeldRef>): HeldIntel {
  const refs: HeldRef[] = items.map((x) => (typeof x === 'string' ? { symbol: x } : x))
  const key = Array.from(new Set(refs.map((r) => (r.securityId != null ? `#${r.securityId}` : r.symbol.toUpperCase())))).sort()
  const q = useQuery({
    queryKey: ['stock-intel-held', key.join(',')],
    enabled: key.length > 0,
    retry: false,
    staleTime: 60_000,
    queryFn: () => fetchHeldIntelRefs(refs),
  })
  return { ready: q.isSuccess, bySymbol: q.data?.bySymbol ?? new Map(), byId: q.data?.byId ?? new Map() }
}

function lineFor(h: IntelHorizon, row: StockIntelligenceRow) {
  const d = row.horizons[String(h) as '5' | '10' | '15']
  const r: IntelRecord | null | undefined = d?.latest
  if (!d || d.status === 'no_record' || !r) return { h, text: 'No record yet' }
  const parts = [
    r.stale ? null : r.session_date, // a stale record's badge already carries its date: show it once
    r.actionable && !r.stale && r.decision && !r.decision_hidden ? r.decision : null,
    EVIDENCE_TEXT[r.evidence_status] ?? null,
    recordBadge(r),
    r.research_note,
  ].filter(Boolean)
  return { h, text: parts.join(' · ') }
}

export default function HoldingIntelLine({
  symbol,
  securityId,
  intel,
}: {
  symbol: string
  /** The holding's permanent id when the screen knows it. Then the match is by id ONLY (a reused symbol must not borrow another stock's line). */
  securityId?: number | null
  intel: HeldIntel
}) {
  if (!intel.ready) return null
  const row = securityId != null ? intel.byId?.get(securityId) : intel.bySymbol.get(symbol.toUpperCase())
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
