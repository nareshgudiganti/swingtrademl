// #238 / gap C1: the classic stock page and the new look read the same stored score. A Brain decision's
// `confidence` is a score only when `score_source` says so ("model" or "combined"); otherwise it is another opinion's
// conviction and neither page may show it as the 5-day model score. Fictional data.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import type { BrainDecision, BrainRun } from '../api/types'
import StockDetail from './pages/StockDetail'
import StockNew from './pages/StockNew'
import { ACTIONABLE } from './recommendationFixtures'

const decision = (over: Partial<BrainDecision>): BrainDecision =>
  ({
    id: 1, run_id: 'r1', symbol: 'INFY', kind: 'idea', recommendation: ACTIONABLE, word: 'TRADE', reasons: ['r'],
    entry_low: 100, entry_high: 102, target: 108, stop: 96, qty: 10, horizon_days: 15, confidence: 0.72,
    honest_score: null, evidence_text: null, downgraded_from: null, downgrade_reason: null, overruled_word: null,
    overrule_reason: null, overruled_by: null, overruled_at: null, ...over,
  }) as BrainDecision

const runOf = (d: BrainDecision) =>
  ({
    run_id: 'r1', kind: 'nightly', as_of: '2026-12-08', live: true, ms: 1, error: null, counts: {}, status: 'done',
    started_at: '2026-12-08T13:20:00Z', banner: { mode: 'NORMAL', headline: 'Steady.' }, book: 'bot', modules: {},
    quality: { overall: null, stale: [] }, sectors: [], situations: [], portfolio: {}, decisions: [d],
  }) as unknown as BrainRun

function render(look: 'classic' | 'new', d: BrainDecision): string {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['brainLatest', 'nightly'], runOf(d))
  client.setQueryData(['plan'], { unrestricted: false, can_manage_plans: false, can_see_real_account: false, features: ['trademind'] })
  const page = look === 'new' ? <StockNew /> : <StockDetail />
  return renderToString(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/trademind/stock/INFY']}>
        <Routes>
          <Route path="/trademind/stock/:symbol" element={page} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}
const text = (html: string) =>
  html.replace(/<!-- -->/g, '').replace(/<[^>]+>/g, ' ').replace(/&#x27;|&apos;/g, "'").replace(/\s+/g, ' ')

describe.each([
  ['a model score', { score_source: 'model' }, true],
  ['a combined score', { score_source: 'combined' }, true],
  ['no score source recorded (older run)', {}, true],
  ['a conviction that is not a score', { score_source: null }, false],
  ['an unknown source', { score_source: 'other_opinion' }, false],
] as const)('%s', (_name, over, shown) => {
  const classic = text(render('classic', decision(over)))
  const modern = text(render('new', decision(over)))

  it('classic and new look agree on whether a score is shown', () => {
    // The classic page's score line is its rank tag ("Rank 1 of 1 today"); the new look prints the number and the rank.
    expect(classic.includes('Rank 1 of 1 today')).toBe(shown)
    expect(modern.includes('72 out of 100')).toBe(shown)
    expect(modern.includes('Rank today #1 of 1')).toBe(shown)
  })
})

it('both pages render the stock at all (the harness is not vacuous)', () => {
  expect(text(render('classic', decision({ score_source: 'model' })))).toContain('INFY')
  expect(text(render('new', decision({ score_source: 'model' })))).toContain('5-day model score')
})
