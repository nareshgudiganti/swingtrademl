// #702: every screen that shows the market banner names the stored reason in plain English, from the run's own
// banner headline (one source), and says so when no reason was stored.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import type { BrainDecision, BrainRun } from '../api/types'
import { bannerReason, NO_BANNER_REASON } from './bannerReason'
import Market from './pages/Market'
import MarketNew from './pages/MarketNew'
import Today from './pages/Today'
import { ACTIONABLE } from './recommendationFixtures'
import { stepDetail } from './stepDetails'

const CONFIRM =
  'The market looks better today, but the brain waits for a second day to confirm before relaxing.'

const decision = {
  id: 1, run_id: 'r1', symbol: 'AAA', kind: 'idea', recommendation: ACTIONABLE, word: 'WATCH', reasons: ['r'],
  entry_low: 100, entry_high: 102, target: 108, stop: 96, qty: 0, horizon_days: 15, confidence: 0.6, honest_score: null,
  evidence_text: null, downgraded_from: null, downgrade_reason: null, overruled_word: null, overrule_reason: null,
  overruled_by: null, overruled_at: null,
} as unknown as BrainDecision

const runWith = (banner: BrainRun['banner']) =>
  ({
    run_id: 'r1', kind: 'nightly', as_of: '2026-12-08', live: true, ms: 1, error: null, counts: {}, status: 'done',
    started_at: '2026-12-08T13:20:00Z', banner, book: 'bot', modules: {}, quality: { overall: null, stale: [] },
    sectors: [], situations: [], portfolio: {}, decisions: [decision],
  }) as unknown as BrainRun

const confirming = runWith({ mode: 'DEFENSIVE', headline: CONFIRM })
const noReason = runWith({ mode: 'DEFENSIVE', headline: null })
const noMode = runWith({ mode: null, headline: null })

const text = (html: string) =>
  html.replace(/<!-- -->/g, '').replace(/<[^>]+>/g, ' ').replace(/&#x27;|&apos;/g, "'").replace(/\s+/g, ' ')

function render(run: BrainRun, screen: 'classic' | 'new' | 'market' | 'marketNew'): string {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['brainLatest', 'nightly'], run)
  client.setQueryData(['plan'], { unrestricted: false, can_manage_plans: false, can_see_real_account: false, features: ['trademind'] })
  return renderToString(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/trademind']}>
        {screen === 'market' ? <Market /> : screen === 'marketNew' ? <MarketNew /> : <Today answerFirst={screen === 'new'} />}
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('the helper', () => {
  it('returns the stored headline, a fallback when none, and nothing without a mode', () => {
    expect(bannerReason(confirming.banner)).toBe(CONFIRM)
    expect(bannerReason(noReason.banner)).toBe(NO_BANNER_REASON)
    expect(bannerReason({ mode: 'DEFENSIVE', headline: '   ' })).toBe(NO_BANNER_REASON)
    expect(bannerReason(noMode.banner)).toBeNull()
  })
})

describe.each([
  ['Today, classic look', 'classic'],
  ['Today, new look', 'new'],
  ['Market page, classic look', 'market'],
  ['Market page, new look', 'marketNew'],
] as const)('%s', (_n, screen) => {
  it('names the stored reason (the two-day confirmation) when the market is DEFENSIVE', () => {
    const html = render(confirming, screen)
    expect(html).toContain('data-testid="banner-reason"')
    expect(text(html)).toContain(CONFIRM)
  })
  it('says no reason was stored when none was', () => {
    expect(text(render(noReason, screen))).toContain(NO_BANNER_REASON)
  })
  it('adds no reason line when the run has no market mode at all', () => {
    expect(render(noMode, screen)).not.toContain('data-testid="banner-reason"')
  })
})

describe('the classic Today picks strip and the market step of the stock page', () => {
  it('the Market View card on the classic Today picks strip names the reason too', () => {
    const html = render(confirming, 'classic')
    expect(html.match(/data-testid="banner-reason"/g)?.length).toBeGreaterThanOrEqual(2) // status strip + picks strip
  })
  it('step 2 (the market) of "how the brain thought" lists the reason, or the fallback', () => {
    const lines = (run: BrainRun) => stepDetail(decision, run, 2).bullets.map((b) => b.text)
    expect(lines(confirming)).toContain(CONFIRM)
    expect(lines(noReason)).toContain(NO_BANNER_REASON)
  })
})
