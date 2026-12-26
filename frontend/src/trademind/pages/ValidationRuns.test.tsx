// V2-M05-T05: the past test runs page, drawn from cached (fictional) data, in the research journal tests' style.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import { matches } from '../menu'
import appSource from '../TradeMindApp.tsx?raw'
import evidenceSource from './EvidenceIndex.tsx?raw'
import { gapText, headline, periodText, type ValidationRun, type ValidationRuns as Data } from '../validationRuns'
import ValidationRuns from './ValidationRuns'

const run: ValidationRun = {
  id: 'demo', title: 'Demo run', report: 'docs/brain/evidence/demo.json', state: 'ok', note: '',
  period_from: '2024-01-01', period_to: '2024-06-30', reviewed_verdict: false,
  lineage: [
    { id: 'model', label: 'Model', value: 'demo_model', source: 'docs/brain/evidence/demo.json (field model)' },
    { id: 'commit', label: 'Code version (commit)', value: null, source: null },
  ],
  missing: [],
  errors: [{ text: 'Demo: one day failed.', source: 'docs/brain/evidence/demo.json (field window.failed_days)' }],
  limitations: [{ text: 'Demo limit.', source: 'docs/brain/evidence/demo.md (its limits section)' }],
}

const demo: Data = {
  runs: [run],
  counts: { runs: 1, unreadable: 0, withheld: 0, without_commit: 1, without_limits: 0 },
  limits: ['Demo: this does not judge a run.'],
}

function html(data?: Data) {
  const client = new QueryClient()
  if (data) client.setQueryData(['validation-runs'], data)
  return renderToString(
    <QueryClientProvider client={client}>
      <MemoryRouter><ValidationRuns /></MemoryRouter>
    </QueryClientProvider>,
  )
}

const text = (h: string) => h.replace(/<!-- -->/g, '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ')

describe('Past test runs', () => {
  it('answers first, then each run with its record and sources', () => {
    const t = text(html(demo))
    expect(t.indexOf('1 past test run is on record.')).toBeLessThan(t.indexOf('Demo run'))
    expect(t).toContain('1 does not record which version of the code made it.')
    for (const part of ['How it was run', 'Missing inputs', 'Errors and problems', 'Limitations']) expect(t).toContain(part)
    expect(t).toContain('demo_model From docs/brain/evidence/demo.json (field model)')
    expect(t).toContain('Demo limit. From docs/brain/evidence/demo.md (its limits section)')
    expect(t).toContain('Demo: this does not judge a run.')
  })

  it('says "Not recorded" for an absent fact and an empty part', () => {
    const t = text(html(demo))
    expect(t).toContain('Code version (commit) Not recorded')
    expect(t).toContain('Missing inputs Not recorded')
  })

  it('links a reviewed run to the Evidence index without repeating its verdict', () => {
    const h = html({ ...demo, runs: [{ ...run, reviewed_verdict: true }] })
    expect(h).toContain('href="/trademind/evidence-index"')
    expect(h).not.toContain('Not proven')
  })

  it('shows why a run has no record', () => {
    const t = text(html({ ...demo, runs: [{ ...run, state: 'withheld', note: 'Demo sealed note.' }] }))
    expect(t).toContain('Demo sealed note.')
    expect(t).toContain('Hidden')
    expect(t).not.toContain('How it was run')
  })

  it('words the counts plainly', () => {
    expect(headline({ ...demo.counts, runs: 0 })).toBe('No past test runs are recorded.')
    expect(headline({ ...demo.counts, runs: 3 })).toBe('3 past test runs are on record.')
    expect(gapText({ runs: 3, unreadable: 1, withheld: 2, without_commit: 2, without_limits: 2 })).toBe(
      '2 do not record which version of the code made them. 2 record no limits of their own. 1 report could not be read on this server. 2 runs are hidden while the blind trial is sealed.',
    )
    expect(periodText({ ...run, period_from: null })).toBe('Days tested not recorded')
  })

  it('shows loading before the answer', () => {
    expect(text(html())).toContain('Loading the past test runs')
  })

  it('is reached from the Evidence index, stays under it in the menu, and others are sent away', () => {
    expect(evidenceSource).toContain('to="/trademind/evidence-index/runs"')
    expect(matches('/trademind/evidence-index/runs', '/trademind/evidence-index')).toBe(true)
    expect(appSource).toMatch(/path="evidence-index\/runs" element=\{ownerConsole \? <ValidationRuns \/> : <Navigate to="\/trademind" replace \/>\}/)
  })
})
