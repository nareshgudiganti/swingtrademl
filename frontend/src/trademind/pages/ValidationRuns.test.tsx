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
  period_from: '2024-01-01', period_to: '2024-06-30', period_label: 'Days tested', reviewed_verdict: false, checks: [],
  lineage: [
    { id: 'model', label: 'Model', value: 'demo_model', source: 'docs/brain/evidence/demo.json (field model)', problem: false },
    { id: 'commit', label: 'Code version (commit)', value: null, source: null, problem: false },
  ],
  missing: [],
  errors: [{ text: 'Demo: one day failed.', source: 'docs/brain/evidence/demo.json (field window.failed_days)', problem: false }],
  limitations: [{ text: 'Demo limit.', source: 'docs/brain/evidence/demo.md (its limits section)', problem: false }],
}

const demo: Data = {
  runs: [run],
  counts: { runs: 1, unreadable: 0, withheld: 0, commit_not_found: 1, limits_not_found: 0, quote_problems: 0 },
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
    expect(t).toContain('For 1 run, this screen found no code version. The report may still say.')
    for (const part of ['How it was run', 'Missing inputs', 'Errors and problems', 'Limitations']) expect(t).toContain(part)
    expect(t).toContain('demo_model From docs/brain/evidence/demo.json (field model)')
    expect(t).toContain('Demo limit. From docs/brain/evidence/demo.md (its limits section)')
    expect(t).toContain('Demo: this does not judge a run.')
  })

  it('says it did not find an absent fact, never that the report does not record it', () => {
    const t = text(html(demo))
    expect(t).toContain('Code version (commit) Not found by this screen. See the report.')
    expect(t).toContain('Missing inputs Nothing found by this screen. See the report.')
    expect(t.toLowerCase()).not.toContain('not recorded')
  })

  it('shows a lost quote as a problem, and recorded zeros apart from errors', () => {
    const lost = { text: 'Demo: a quote is gone.', source: 'docs/brain/evidence/demo.md', problem: true }
    const zero = { text: 'Demo counted twice: 0.', source: 'docs/brain/evidence/demo.json (field x)', problem: false }
    const h = html({ ...demo, runs: [{ ...run, errors: [], missing: [lost], checks: [zero] }], counts: { ...demo.counts, quote_problems: 1 } })
    expect(h).toMatch(/<li class="tm-warn">Demo: a quote is gone\./)
    const t = text(h)
    expect(t).toContain('1 checked quote is no longer in the report.')
    expect(t).toContain('Checks that found no problem')
    expect(t).toContain('Errors and problems Nothing found by this screen.')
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
    expect(gapText({ runs: 3, unreadable: 1, withheld: 2, commit_not_found: 2, limits_not_found: 2, quote_problems: 0 })).toBe(
      'For 2 runs, this screen found no code version. For 2 runs, it found no limits. The report may still say. 1 report could not be read on this server. 2 runs are hidden while the blind trial is sealed.',
    )
    expect(periodText({ ...run, period_from: null })).toBe('Days tested not found by this screen')
    expect(periodText({ ...run, period_from: null, lineage: [{ ...run.lineage[0]!, id: 'period' }] })).toBe('Days tested: open to see')
    expect(periodText({ ...run, period_label: 'Stored ideas' })).toBe('Stored ideas 2024-01-01 to 2024-06-30')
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
