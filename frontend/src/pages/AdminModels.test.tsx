import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import adminSource from './AdminUsers.tsx?raw'
import pageSource from './AdminModels.tsx?raw'
import { ModelOverviewView, type ModelOverview, type TrainServe, type TrainServeReport } from './AdminModels'

const DATA: ModelOverview = {
  horizons: {
    '5': [
      {
        id: 2, name: 'swing_a', version: 'v1', algorithm: 'lightgbm', horizon_days: 5, status: 'ACTIVE',
        approval: { live_approved: true, label: 'Approved: the live scan loads it', role: 'prod', role_recorded: true, approved_at: null, approved_by: 'not recorded' },
        evidence: { trained_at: 'not recorded', training_samples: 1200, accuracy: 'not recorded', precision: 0.5, evaluation_report_link: 'not recorded' },
        last_scored_at: 'never scored', last_shadow_lane_day: null,
        brain_usage: { state: 'unknown', label: 'not recorded', last_session: null },
      },
    ],
    '15': [],
  },
  jobs: { worker_alive: false, runs_available: true, rows: [
    { id: 'h05_daily', about: '5-day evaluation lane', scheduled: false, schedule: null, next_run: null, last_started_at: null, last_status: null },
  ] },
  not_recorded: ['Who approved each model'],
}

describe('admin model overview', () => {
  it('is a tab of the admin screen and calls only the read route', () => {
    expect(adminSource).toContain('<AdminModels')
    expect(pageSource).toContain("'/admin/console/models'")
    expect(pageSource).not.toMatch(/method:\s*'(PUT|POST|DELETE|PATCH)'/)
  })
  it('shows identity, approval, unknown fields in words and an empty horizon', () => {
    const html = renderToStaticMarkup(<ModelOverviewView data={DATA} />)
    expect(html).toContain('swing_a')
    expect(html).toContain('5 trading days ahead')
    expect(html).toContain('Approved by: not recorded')
    expect(html).toContain('never scored')
    expect(html).toContain('No approved or frozen 15-day model found.')
    expect(html).toContain('not scheduled (switched off)')
    expect(html).toContain('not reporting')
    expect(html).not.toContain('<button')
  })
})

const report = (key: string, state: TrainServeReport['state'], extra: Partial<TrainServeReport> = {}): TrainServeReport => ({
  key, title: `${key} report`, state, report_day: null, written_at: null, written_at_source: null, file: null,
  summary: `${key} summary`, models: [], ...extra,
})

describe('train/serve evidence (V2-M03-T03)', () => {
  it('shows each state in its own words with the report date and time', () => {
    const train_serve: TrainServe = {
      stale_after_days: 9,
      reports: [
        report('parity', 'passing', {
          report_day: '2026-12-13', written_at: '2026-12-13T03:00:00+00:00', written_at_source: 'file', file: 'model-parity-2026-W50.json',
          models: [{ name: 'swing_5d', state: 'passing', note: 'matches' }],
        }),
        report('drift', 'mismatch', {
          report_day: '2026-12-13', written_at: '2026-12-13T03:00:00+00:00', written_at_source: 'report',
          models: [{ name: 'swing_5d', state: 'mismatch', note: 'alarm' }],
        }),
        report('basis_drift', 'stale', { report_day: '2026-11-29', written_at: '2026-11-29T03:00:00+00:00', written_at_source: 'report' }),
      ],
    }
    const html = renderToStaticMarkup(<ModelOverviewView data={{ ...DATA, train_serve }} />)
    expect(html).toContain('Passing')
    expect(html).toContain('Mismatch or failed check')
    expect(html).toContain('Stale: not current')
    expect(html).toContain('Report for 2026-12-13')
    expect(html).toContain('Report for 2026-11-29')
    expect(html).toContain('13/12/2026') // written time in IST
    expect(html).toContain('(file time)')
    expect(html).toContain('swing_5d: mismatch (alarm)')
    expect(html).toContain('model-parity-2026-W50.json')
  })

  it('shows missing evidence as unavailable, never as passing', () => {
    const train_serve: TrainServe = {
      stale_after_days: 9,
      reports: [report('parity', 'unavailable'), report('drift', 'unavailable'), report('basis_drift', 'unavailable')],
    }
    const html = renderToStaticMarkup(<ModelOverviewView data={{ ...DATA, train_serve }} />)
    expect(html.match(/Not available: no evidence/g)).toHaveLength(3)
    expect(html).toContain('No report date')
    expect(html).not.toContain('Passing')
  })

  it('says the evidence is not available when the server sends none', () => {
    const html = renderToStaticMarkup(<ModelOverviewView data={DATA} />)
    expect(html).toContain('Train/serve checks')
    expect(html).toContain('Not available: the server sent no train/serve evidence.')
    expect(html).not.toContain('Passing')
  })

  it('treats a state word it does not know as unavailable', () => {
    const odd = { ...report('parity', 'unavailable'), state: 'great' as TrainServeReport['state'] }
    const html = renderToStaticMarkup(<ModelOverviewView data={{ ...DATA, train_serve: { stale_after_days: 9, reports: [odd] } }} />)
    expect(html).toContain('Not available: no evidence')
    expect(html).not.toContain('Passing')
  })
})

describe('train/serve evidence review follow-ups', () => {
  it('treats inherited object words like toString as unavailable, not as a blank label', () => {
    for (const word of ['toString', 'constructor', '__proto__']) {
      const odd = { ...report('parity', 'unavailable'), state: word as TrainServeReport['state'] }
      const html = renderToStaticMarkup(<ModelOverviewView data={{ ...DATA, train_serve: { stale_after_days: 9, reports: [odd] } }} />)
      expect(html).toContain('Not available: no evidence')
    }
  })

  it('marks the model rows of a stale report as an old result', () => {
    const stale = report('drift', 'stale', {
      report_day: '2026-11-29', models: [{ name: 'swing_5d', state: 'passing', note: 'ok' }],
    })
    const html = renderToStaticMarkup(<ModelOverviewView data={{ ...DATA, train_serve: { stale_after_days: 9, reports: [stale] } }} />)
    expect(html).toContain('swing_5d: passing (ok), as of 2026-11-29 (not current)')
  })

  it('does not add the old-result note to a current report', () => {
    const fresh = report('drift', 'passing', {
      report_day: '2026-12-13', models: [{ name: 'swing_5d', state: 'passing', note: 'ok' }],
    })
    const html = renderToStaticMarkup(<ModelOverviewView data={{ ...DATA, train_serve: { stale_after_days: 9, reports: [fresh] } }} />)
    expect(html).not.toContain('not current)')
  })

  it('keys model rows so a repeated model name is not a duplicate key', () => {
    expect(pageSource).not.toContain('key={m.name}')
    const twice = report('drift', 'mismatch', {
      models: [{ name: 'a', state: 'mismatch', note: 'alarm' }, { name: 'a', state: 'passing', note: 'ok' }],
    })
    const html = renderToStaticMarkup(<ModelOverviewView data={{ ...DATA, train_serve: { stale_after_days: 9, reports: [twice] } }} />)
    expect(html).toContain('a: mismatch (alarm)')
    expect(html).toContain('a: passing (ok)')
  })
})
