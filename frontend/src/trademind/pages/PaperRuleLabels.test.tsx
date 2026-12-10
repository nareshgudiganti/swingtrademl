// E-d: the paper screens say which time-stop rule the results used (15 sessions vs 30 calendar days) and list the
// production rules the simulation does not apply. Drawn from cached data; the words come from the server.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import type { ForwardToday, RulesBlock } from '../paperForward'
import { RuleLabels } from '../PaperRuleLabels'
import PaperObservatory from './PaperObservatory'
import { RunView } from './PaperObservatory'
import type { PaperRunSummary } from '../paperObservatory'

const rules: RulesBlock = {
  this_run: { rule_version: 'brain-plan:v1', kind: 'sessions', value: 15, text: '15 sessions (brain-plan:v1)' },
  v1: { rule_version: 'v1', kind: 'calendar_days', value: 30, text: '30 calendar days (v1)' },
  versions: ['brain-plan:v1'],
  mixed: false,
  note: 'Results made under different time-stop rules are never added together or compared as like with like.',
  not_applied: ['regime deployable ceiling (services/deployable.py)', "the brain's one reserved slot"],
  not_applied_recorded: false,
}
const text = (html: string) => html.replace(/<!-- -->/g, '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ')

describe('the rule block on the forward Today tab', () => {
  it('shows the run rule and the v1 rule apart, and the rules left out', () => {
    const html = text(renderToString(<RuleLabels rules={rules} />))
    expect(html).toContain('15 sessions (brain-plan:v1)')
    expect(html).toContain('30 calendar days (v1)')
    expect(html).toContain('App rules this simulation does not apply')
    expect(html).toContain('regime deployable ceiling')
    expect(html).toContain('the run stored no list of its own yet')
    expect(html).not.toContain('more than one rule')
  })

  it('warns when one observation holds results under two rule versions', () => {
    const html = text(
      renderToString(<RuleLabels rules={{ ...rules, mixed: true, versions: ['brain-plan:v1', 'hz-rules-v1:5D'], not_applied_recorded: true }} />),
    )
    expect(html).toContain('more than one rule (brain-plan:v1, hz-rules-v1:5D)')
    expect(html).toContain('Do not add or compare them as one result')
    expect(html).not.toContain('stored no list of its own')
  })

  it('an older server (no rules block) says the rule is not recorded, never a guess', () => {
    const html = text(renderToString(<RuleLabels rules={undefined} />))
    expect(html).toContain('The time-stop rule is not recorded for this observation')
    expect(html).not.toContain('sessions (')
  })

  it('appears on the Today tab from cached data', () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
    client.setQueryData(['paper-forward-runs'], {
      runs: [{ run_key: 'obs-1', active: true, model: 'm', start_session: '2026-08-05', planned_sessions: 60 }],
    })
    const today = {
      run_key: 'obs-1', run_id: 1, active: true, model: 'm', start_session: '2026-08-05', stocks: 1, observation_day: 1,
      planned_sessions: 60, provisional: true, late_days: 0, last_job: null, figures_as_of: null, market_mode: null,
      mode_source: null, availability: null, groups: [], portfolios: [],
      benchmark: { symbol: 'NIFTY 50', available: false, assumed_cost: 0.001 }, failed_checks: [], unreviewed_days: [],
      split_warnings: [], rules,
    } as unknown as ForwardToday
    client.setQueryData(['paper-today', 'obs-1'], today)
    const html = text(renderToString(<QueryClientProvider client={client}><PaperObservatory /></QueryClientProvider>))
    expect(html).toContain('Rules these results used')
    expect(html).toContain('15 sessions (brain-plan:v1)')
    expect(html).toContain('30 calendar days (v1)')
  })
})

describe('the run header of the Observatory', () => {
  const run = {
    id: 7, run_key: 'p5d-dry-1', rule_version: 'hz-rules-v1:5D', policy_version: null, research_only: false,
    horizon_days: 5, prediction_horizon_days: null, holding_period_sessions: 5,
    model: { id: null, name: null, version: null, role: null, train_end: null }, run_kind: null,
    first_session: '2026-06-01', last_session: '2026-08-31', created_at: '2026-12-04T10:00:00+00:00',
    details_recorded: false, portfolios: 100, validation_portfolios: 1,
    time_stop: { rule_version: 'hz-rules-v1:5D', kind: 'sessions', value: 5, text: '5 sessions (hz-rules-v1:5D)' },
    v1_time_stop: rules.v1,
  }
  const summary = {
    run, groups: [], portfolios: [], validation_excluded: [], starts: [], balances: [],
    market_mode_coverage: { source: null, counts: null, note: 'Not recorded for this run' },
    provenance_mix: { source: null, counts: null, note: 'Not recorded for this run' },
    limitations: { source: 'standard', items: [] },
  } as unknown as PaperRunSummary

  it("names this run's time stop and the v1 rule it is never mixed with", () => {
    const html = text(renderToString(<RunView s={summary} onPortfolio={() => {}} />))
    expect(html).toContain('5 sessions (hz-rules-v1:5D)')
    expect(html).toContain('30 calendar days (v1)')
    expect(html).toContain('results are never mixed')
  })

  it('an older server shows "not recorded", not a guess', () => {
    const old = { ...summary, run: { ...run, time_stop: undefined, v1_time_stop: undefined } } as unknown as PaperRunSummary
    const html = text(renderToString(<RunView s={old} onPortfolio={() => {}} />))
    expect(html).toContain('Time stop of this run Not recorded')
    expect(html).not.toContain('calendar days (v1)')
  })
})
