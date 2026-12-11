// The new-look stock page: when the plan does not include the score trail or the price history, the summary cards say
// "Not included in your plan" instead of showing empty data; when the plan grants them they do not. Fictional data.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import type { BrainDecision, BrainRun } from '../api/types'
import { NOT_IN_PLAN } from '../lib/capabilities'
import StockNew from './pages/StockNew'
import { ACTIONABLE } from './recommendationFixtures'

const decision = {
  id: 1, run_id: 'r1', symbol: 'INFY', kind: 'idea', recommendation: ACTIONABLE, word: 'TRADE', reasons: ['r'],
  entry_low: 100, entry_high: 102, target: 108, stop: 96, qty: 10, horizon_days: 15, confidence: 0.72, score_source: 'model',
  honest_score: null, evidence_text: null, downgraded_from: null, downgrade_reason: null, overruled_word: null,
  overrule_reason: null, overruled_by: null, overruled_at: null,
} as unknown as BrainDecision
const run = {
  run_id: 'r1', kind: 'nightly', as_of: '2026-12-08', live: true, ms: 1, error: null, counts: {}, status: 'done',
  started_at: '2026-12-08T13:20:00Z', banner: { mode: 'NORMAL', headline: 'Steady.' }, book: 'bot', modules: {},
  quality: { overall: null, stale: [] }, sectors: [], situations: [], portfolio: {}, decisions: [decision],
} as unknown as BrainRun

function render(trademindView: boolean): string {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['brainLatest', 'nightly'], run)
  client.setQueryData(['plan'], { unrestricted: false, can_manage_plans: false, can_see_real_account: false, features: ['trademind'] })
  client.setQueryData(['me-capabilities'], {
    plan: 'pro', unrestricted: false, previewing: false,
    capabilities: { 'trademind.view': { allowed: trademindView, reason: trademindView ? null : 'plan' } },
  })
  return renderToString(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/trademind/stock/INFY']}>
        <Routes>
          <Route path="/trademind/stock/:symbol" element={<StockNew />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  ).replace(/<!-- -->/g, '')
}

describe('new-look stock page, plan without the score trail and price history', () => {
  it('the summary cards say "Not included in your plan" (score trail and price)', () => {
    const html = render(false)
    expect(html).toContain(`Score trail: ${NOT_IN_PLAN}`)
    expect(html).toContain(`Price history: ${NOT_IN_PLAN}`)
    expect(html).not.toContain('The day-by-day list starts with the next daily check.')
  })
  it('with trademind.view granted they do not say it', () => {
    const html = render(true)
    expect(html).not.toContain(`Score trail: ${NOT_IN_PLAN}`)
    expect(html).not.toContain(`Price history: ${NOT_IN_PLAN}`)
    expect(html).toContain('The day-by-day list starts with the next daily check.')
  })
})
