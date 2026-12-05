// #284: the Today tab, drawn from cached data (no network).
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import { reasonText, type ForwardToday } from '../paperForward'
import PaperObservatory from './PaperObservatory'

const today: ForwardToday = {
  run_key: 'obs-1', run_id: 1, active: true, model: 'swing_classifier@v2', start_session: '2026-08-05', stocks: 49,
  observation_day: 2, planned_sessions: 60, provisional: true, late_days: 2,
  last_job: { session_date: '2026-08-06', status: 'late', reason: 'processed after its own date', runtime_s: 70 },
  figures_as_of: '2026-08-06', market_mode: 'NORMAL', mode_source: 'derived',
  availability: { data: { ok: true, detail: '49 of 49' }, model: { ok: false, detail: '0' } },
  groups: [{ policy: 'momentum', label: 'Momentum', portfolios: 3, day_return: 0.001, total_return: -0.012, open_trades: 4, completed_trades: 1 }],
  portfolios: [],
  benchmark: { symbol: 'NIFTY 50', available: false, note: 'No index prices are stored.', assumed_cost: 0.001 },
  failed_checks: [{ session_date: '2026-08-06', name: 'model_scores_present', component: 'model', expected: 'at least one stored score', actual: '0' }],
  unreviewed_days: ['2026-08-05', '2026-08-06'],
  split_warnings: [{ date: '2026-08-06', stocks: 'AAA', portfolios: ['syn-028'] }],
}

describe('Paper Observatory Today tab', () => {
  it('is the opening tab and says what is missing', () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
    client.setQueryData(['paper-forward-runs'], {
      runs: [{ run_key: 'obs-1', active: true, model: 'm', start_session: '2026-08-05', planned_sessions: 60 }],
    })
    client.setQueryData(['paper-today', 'obs-1'], today)
    const html = renderToString(<QueryClientProvider client={client}><PaperObservatory /></QueryClientProvider>)
      .replace(/<!-- -->/g, '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ')
    expect(html).toContain('Day 2 of 60')
    expect(html).toContain('Provisional')
    expect(html).toContain('-1.20%')
    expect(html).toContain('Market comparison not available. No index prices are stored.')
    expect(html).toContain('The model has scores')
    expect(html).toContain('Done late (rebuilt afterwards)')
    expect(html).toContain('Portfolios affected: syn-028')
    expect(reasonText('no_free_slot')).toBe('No free place for another stock')
    expect(reasonText('held_back: brain_word: WATCH')).toBe('The Brain said no (WATCH)')
    expect(reasonText('something_new')).toBe('something_new')
    expect(html).toContain('Not known') // the Brain: nothing stored, nothing invented
  })
})
