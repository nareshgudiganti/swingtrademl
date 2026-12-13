import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import source from './AdminScoringData.tsx?raw'
import { ScoringDataView, type DataFreshness, type ScoringCoverage } from './AdminScoringData'

// Fictional numbers.
const COV: ScoringCoverage = {
  session: '2026-12-09',
  totals: { intended: 100, scored: 90, stale: 6, missing: 4, coverage: 0.9 },
  models: [{ model: 'swing_a', tier: 'large', intended: 100, scored: 90, stale: 6, missing: 4, coverage: 0.9, latest_scoring_at: '2026-12-09T11:30:00+05:30', latest_scored_session: '2026-12-09' }],
  brain_nightly: { ideas_decided: 10, with_model_score: 8, without_model_score: 2, note: 'Ideas decided is not ideas scored.' },
  note: 'Checked is not scored.',
}
const FRESH: DataFreshness = {
  sources: [
    { key: 'price', label: 'daily prices', state: 'ok', latest: '2026-12-09', expected: '2026-12-09', trading_days_behind: null, publishes: 'after the close', detail: 'Newest day is in.' },
    { key: 'delivery', label: 'delivery', state: 'stale', latest: '2026-12-05', expected: '2026-12-09', trading_days_behind: 2, publishes: 'evening file', detail: 'Overdue.' },
  ],
  needs_a_look: ['delivery'],
}

describe('admin scoring and data card', () => {
  it('shows coverage per model and freshness per source as served', () => {
    const html = renderToStaticMarkup(<ScoringDataView coverage={COV} freshness={FRESH} />)
    expect(html).toContain('90 of 100 scored')
    expect(html).toContain('Brain last night: 8 of 10')
    expect(html).toContain('Late: needs a look')
    expect(html).toContain('Needs a look: delivery.')
  })
  it('shows a plain label for the ok_quiet state, never the raw word', () => {
    const fresh: DataFreshness = {
      sources: [{ key: 'results', label: 'results dates', state: 'ok_quiet', latest: '2026-12-01', expected: null, trading_days_behind: null, publishes: 'morning', detail: 'Loaded fine, nothing new.' }],
      needs_a_look: [],
    }
    const html = renderToStaticMarkup(<ScoringDataView coverage={COV} freshness={fresh} />)
    expect(html).toContain('OK (nothing new)')
    expect(html).not.toContain('ok_quiet')
  })
  it('says not available when a read failed, per half', () => {
    const html = renderToStaticMarkup(<ScoringDataView coverage={null} freshness={FRESH} />)
    expect(html).toContain('Not available right now.')
    expect(html).toContain('daily prices')
  })
  it('only reads the two served routes and computes nothing', () => {
    expect(source).toContain("'/ops/scoring-coverage'")
    expect(source).toContain("'/ops/data-freshness'")
    expect(source).not.toMatch(/method:\s*'(POST|PUT|DELETE)'/)
  })
})
