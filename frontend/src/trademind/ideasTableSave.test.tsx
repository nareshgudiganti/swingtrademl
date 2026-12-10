// Reach for the one-tap save: the shared ideas table (Discover and Today top ideas) offers "Save to my watchlist"
// on each idea row and not on a holding row. Fictional symbols.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import type { BrainDecision } from '../api/types'
import { IdeasTable } from './IdeasTable'
import { ACTIONABLE } from './recommendationFixtures'

const dec = (over: Partial<BrainDecision> = {}): BrainDecision =>
  ({
    id: 7, run_id: 'run-x', symbol: 'ZZTEST', kind: 'idea', recommendation: ACTIONABLE, word: 'WATCH', reasons: ['r'],
    entry_low: null, entry_high: null, target: null, stop: null, qty: 0, horizon_days: 15, confidence: 0.6,
    honest_score: null, evidence_text: null, downgraded_from: null, downgrade_reason: null, overruled_word: null,
    overrule_reason: null, overruled_by: null, overruled_at: null, ...over,
  }) as BrainDecision

const draw = (rows: BrainDecision[]) =>
  renderToString(
    <QueryClientProvider client={new QueryClient()}>
    <MemoryRouter>
      <IdeasTable rows={rows} sorter={{ key: null, dir: 'desc', toggle: () => {} } as never} rankOf={() => 1} tierOf={() => undefined} />
    </MemoryRouter>
    </QueryClientProvider>,
  )

describe('save button in the shared ideas table', () => {
  it('shows one Save button per idea row', () => {
    const out = draw([dec(), dec({ id: 8, symbol: 'ZZTWO' })])
    expect(out.match(/Save to my watchlist/g)).toHaveLength(2)
  })
  it('shows none on a holding row', () => {
    expect(draw([dec({ kind: 'holding', word: 'HOLD' } as Partial<BrainDecision>)])).not.toContain('Save to my watchlist')
  })
})
