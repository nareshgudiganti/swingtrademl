// Discover's sector column and sector filter, read from the sector ranking the brain STORED on its last run (the
// stock-intelligence collection's `sector` block), not from a separate sector map. A stock with no sector says
// "No sector"; nothing is guessed. Display only.
import { useQuery } from '@tanstack/react-query'

import { api } from '../api/client'
import type { StockIntelligenceRow } from '../api/stockIntelligence'

export const NO_SECTOR = 'No sector'
const CHUNK = 200 // the collection read takes at most 200 stocks per call

export interface StoredSectors {
  /** SYMBOL -> sector name; null = no sector (or no rank). Used by the sector filter and rail. */
  sectorOf: Record<string, string | null>
  /** SYMBOL -> the line shown under the stock: "Banks · rank 2 of 15", or "No sector". */
  noteOf: Record<string, string>
}

/** Pure: build both maps for the symbols asked for. A symbol the server did not return is "No sector". */
export function storedSectors(symbols: string[], rows: StockIntelligenceRow[]): StoredSectors {
  const byKey = new Map<string, StockIntelligenceRow>()
  for (const r of rows) {
    for (const k of [r.identity.current_symbol, r.identity.symbol]) if (k) byKey.set(k.toUpperCase(), r)
  }
  const sectorOf: Record<string, string | null> = {}
  const noteOf: Record<string, string> = {}
  for (const sym of symbols) {
    const sec = byKey.get(sym.toUpperCase())?.sector
    if (sec && sec.status === 'ranked') {
      const name = sec.name ?? sec.sector
      sectorOf[sym] = name
      noteOf[sym] = sec.rank != null ? `${name} · rank ${sec.rank}${sec.of_total ? ` of ${sec.of_total}` : ''}` : (name ?? NO_SECTOR)
    } else if (sec && sec.status === 'not_ranked' && sec.sector) {
      sectorOf[sym] = sec.sector
      noteOf[sym] = `${sec.sector} · not ranked on the last run`
    } else {
      sectorOf[sym] = null
      noteOf[sym] = NO_SECTOR
    }
  }
  return { sectorOf, noteOf }
}

export function useStoredSectors(symbols: string[]) {
  return useQuery({
    queryKey: ['stored-sectors', symbols.join(',')],
    queryFn: async (): Promise<StoredSectors> => {
      const chunks: string[][] = []
      for (let i = 0; i < symbols.length; i += CHUNK) chunks.push(symbols.slice(i, i + CHUNK))
      const pages = await Promise.all(chunks.map((c) => api.stockIntelligenceList({ symbol: c, horizon: [5], limit: CHUNK })))
      return storedSectors(symbols, pages.flatMap((p) => p.stocks))
    },
    enabled: symbols.length > 0,
    retry: false,
    staleTime: 5 * 60_000,
  })
}
