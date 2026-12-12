// #379 line 4: the Paper Observatory page's controls (policy, setup, starting money, start day, validation, prediction
// horizon) and what they send. Fictional data; drawn from cached data, no network.
import { renderToString } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'

import { api } from '../api/client'
import type { PaperRunSummary } from './paperObservatory'
import { filterActive, filterParams, startDay, startLabel } from './paperObservatory'
import { PaperFilterBar } from './pages/PaperObservatory'

const clean = (h: string) => h.replace(/<!-- -->/g, '')
const whole = {
  run: { id: 7, first_session: '2026-06-01', run_key: 'k', horizon_days: 5 },
  groups: [], validation_excluded: [], starts: [0, 2, 4], balances: [10000, 25000], limitations: { source: 'standard', items: [] },
  portfolios: [
    { id: 1, setup_key: 'setup-02' }, { id: 2, setup_key: 'setup-01' }, { id: 3, setup_key: 'setup-01' },
  ],
} as unknown as PaperRunSummary

describe('what the controls send', () => {
  it('only the choices that are set, and start day 0 counts as set', () => {
    expect(filterParams({})).toEqual({})
    expect(filterActive({})).toBe(false)
    expect(filterParams({ policy: 'momentum', setup: 'setup-07', balanceInr: 10000, startOffset: 0, validation: true })).toEqual({
      policy: 'momentum', setup: 'setup-07', balance_inr: 10000, start_offset: 0, validation: true,
    })
    expect(filterActive({ startOffset: 0 })).toBe(true)
    expect(filterParams({ validation: false })).toEqual({}) // unticked = left out by the server's default
  })
  it('the run route gets them in its query string, and the run list gets the horizon', async () => {
    const urls: string[] = []
    vi.stubGlobal('fetch', vi.fn(async (u: string) => { urls.push(String(u)); return new Response('{}') }))
    await api.paperRun(7, filterParams({ policy: 'model_only', startOffset: 0, validation: true }))
    await api.paperRun(7)
    await api.paperRuns(10)
    await api.paperRuns()
    vi.unstubAllGlobals()
    expect(urls[0]).toContain('/paper/observatory/runs/7?')
    expect(urls[0]).toContain('policy=model_only')
    expect(urls[0]).toContain('start_offset=0')
    expect(urls[0]).toContain('validation=true')
    expect(urls[1]).toMatch(/runs\/7$/)
    expect(urls[2]).toContain('/paper/observatory/runs?horizon_days=10')
    expect(urls[3]).toMatch(/runs$/)
  })
})

describe('the start day is derived from the offset', () => {
  it('first day plus trading sessions, skipping weekends and listed holidays', () => {
    expect(startDay('2026-06-01', 0)).toBe('2026-06-01')
    expect(startDay('2026-06-01', 2)).toBe('2026-06-03') // Mon + 2 sessions = Wed
    expect(startDay('2026-06-04', 2)).toBe('2026-06-08') // Thu + 2 = Fri, Mon
    expect(startDay('2026-06-04', 2, ['2026-06-05'])).toBe('2026-06-09') // Fri is a holiday
    expect(startDay(null, 2)).toBeNull()
    expect(startLabel(0, '2026-06-01')).toBe('First day')
    expect(startLabel(4, '2026-06-01')).toBe('4 trading days later (5 Jun)')
    expect(startLabel(4, null)).toBe('4 trading days later')
  })
})

describe('the filter bar', () => {
  const draw = (filters = {}, matched: { matched: number; of: number } | null = null) =>
    clean(renderToString(<PaperFilterBar whole={whole} filters={filters} onChange={() => {}} matched={matched} />))
  it('offers the three groups, the run\'s own setups (once each), its money and its starts', () => {
    const h = draw()
    expect(h).toContain('Momentum')
    expect(h).toContain('Model only')
    expect(h).toContain('Brain-filtered')
    expect(h.match(/>setup-01</g)?.length).toBe(1)
    expect(h).toContain('>setup-02<')
    expect(h).toContain('₹10,000')
    expect(h).toContain('First day')
    expect(h).toContain('2 trading days later (3 Jun)')
    expect(h).toContain('Only the validation portfolio')
  })
  it('shows how many portfolios match, and says so when none do; nothing when no filter is on', () => {
    expect(draw({})).not.toContain('Showing')
    expect(draw({ policy: 'momentum' }, { matched: 11, of: 100 })).toContain('Showing 11 of 100 portfolios in this run.')
    expect(draw({ setup: 'setup-99' }, { matched: 0, of: 100 })).toContain('None match these choices.')
  })
  it('the reset button is off until something is chosen', () => {
    expect(draw()).toMatch(/data-testid="paper-obs-filter-reset"[^>]*disabled/)
    expect(draw({ startOffset: 0 })).not.toMatch(/data-testid="paper-obs-filter-reset"[^>]*disabled/)
  })
})
