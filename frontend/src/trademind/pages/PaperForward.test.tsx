// #284: the Today tab, drawn from cached data (no network).
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import { evidenceText, reasonText, type ForwardToday } from '../paperForward'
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
  coverage: { declared: 49, eligible: 10, scored_latest: 10, eligible_coverage: 1, overall_coverage: 10 / 49,
    missing_eligible_scores: [], not_eligible: [{ symbol: 'AAA', reason: 'the model stored no score' }] },
  latest_closed_session: '2026-08-10', pending_days: ['2026-08-07', '2026-08-10'],
  evidence: { genuine_complete: 0, genuine_incomplete: 0, reconstructed: 2 },
  plan: { version: 'brain-plan:v1', target: 0.08, stop: 0.04, half_out: 0.05, horizon_sessions: 15 },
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
    expect(html).toContain('2 rebuilt afterwards (not genuine)')
    expect(html).toContain('sell at +8%, stop at -4%, half out at +5%, at most 15 trading days')
    expect(html).toContain('2 (2026-08-07, 2026-08-10)')
    expect(evidenceText('late')).toContain('never counted as genuine')
    expect(evidenceText('complete', false)).toContain('some inputs were missing')
    expect(html).toContain('49 declared · 10 eligible')
    expect(html).toContain('10 of 10 eligible (100%) · 20% of all 49 declared')
    expect(html).toContain('Declared stocks not traded: 1')
    expect(html).toContain('Not known') // the Brain: nothing stored, nothing invented
  })
})
