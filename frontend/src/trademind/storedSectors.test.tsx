// Discover reads each stock's sector and rank from the sector ranking the brain stored on its last run. A stock
// with no sector says "No sector"; nothing is guessed. Fictional stocks.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import type { StockIntelligenceRow, StoredSector } from '../api/stockIntelligence'
import type { BrainDecision } from '../api/types'
import { IdeasTable } from './IdeasTable'
import { ACTIONABLE } from './recommendationFixtures'
import { NO_SECTOR, storedSectors } from './storedSectors'

const row = (symbol: string, sector: StoredSector | null): StockIntelligenceRow =>
  ({ identity: { security_id: 1, symbol, name: null, status: 'ok' }, context: {}, horizons: {}, sector }) as unknown as StockIntelligenceRow

const RANKED: StoredSector = { status: 'ranked', sector: 'NIFTY FAKE', name: 'Fakebanks', rank: 2, of_total: 15, rotation: 'leading', in_top_sectors: true }
const NONE: StoredSector = { status: 'no_sector', sector: null, name: null, rank: null, in_top_sectors: null }

describe('stored sectors for Discover', () => {
  const m = storedSectors(['ZZONE', 'ZZNONE', 'ZZGONE'], [row('ZZONE', RANKED), row('ZZNONE', NONE)])
  it('a ranked stock shows its stored sector and rank', () => {
    expect(m.sectorOf.ZZONE).toBe('Fakebanks')
    expect(m.noteOf.ZZONE).toBe('Fakebanks · rank 2 of 15')
  })
  it('an unmapped stock, and one the server did not return, say "No sector", never a guess', () => {
    expect(m.noteOf.ZZNONE).toBe(NO_SECTOR)
    expect(m.noteOf.ZZGONE).toBe('No sector')
    expect(m.sectorOf.ZZNONE).toBeNull()
    expect(m.sectorOf.ZZGONE).toBeNull()
  })
  it('an older server with no sector block gives "No sector" too', () => {
    expect(storedSectors(['ZZONE'], [row('ZZONE', null)]).noteOf.ZZONE).toBe('No sector')
  })

  it('the Discover table shows the stored rank under the stock and "No sector" for an unmapped one', () => {
    const dec = (symbol: string, id: number) =>
      ({ id, run_id: 'r', symbol, kind: 'idea', recommendation: ACTIONABLE, word: 'WATCH', reasons: ['r'], entry_low: null, entry_high: null,
        target: null, stop: null, qty: 0, horizon_days: 15, confidence: 0.6, honest_score: null, evidence_text: null, downgraded_from: null,
        downgrade_reason: null, overruled_word: null, overrule_reason: null, overruled_by: null, overruled_at: null }) as BrainDecision
    const out = renderToString(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <IdeasTable
            rows={[dec('ZZONE', 1), dec('ZZNONE', 2)]}
            sorter={{ key: null, dir: 'desc', toggle: () => {} } as never}
            rankOf={() => 1}
            tierOf={() => undefined}
            sectorOf={m.sectorOf}
            sectorNote={m.noteOf}
          />
        </MemoryRouter>
      </QueryClientProvider>,
    ).replace(/<!-- -->/g, '')
    expect(out).toContain('Fakebanks · rank 2 of 15')
    expect(out).toContain('No sector')
  })
})
