// Feature 3: similar past cases on the idea cards (5-day only). Counts and dates; "Insufficient evidence" below the
// threshold; never proof, validation or a chance of success; historical and forward evidence kept apart.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import type { BrainDecision } from '../../api/types'
import { ACTIONABLE } from '../recommendationFixtures'
import type { SimilarCases, SimilarCasesItem } from './api'
import LiveIdeaCard from './LiveIdeaCard'
import { SimilarCasesCompact, SimilarCasesView } from './SimilarCases'
import { IdeasTable } from '../IdeasTable'

const item = (over: Partial<SimilarCasesItem> = {}, hist: Partial<SimilarCasesItem['historical']> = {}): SimilarCasesItem => ({
  horizon_days: 5, recorded: true, status: 'enough_cases',
  headline: 'A count of past situations that looked like this one. It is history, not proof that the model works and not a chance of success.',
  min_cases: 30,
  model: { name: 'swing_classifier', version: 'v2', note: 'The model that scored this idea; the cases are market history, not its results' },
  historical: {
    similar_cases: 42, situation: 'market calm · stock up', widened: ['volatility'], stock_graded_days: 310,
    stock_evidence_range: { from: '2029-03-05', to: '2031-05-23' }, ...hist,
  },
  forward: { finished_records: 4, ended: { target: 3, stop: 1 }, range: { from: '2031-05-05', to: '2031-05-15' } },
  ...over,
})

const text = (html: string) =>
  html.replace(/<!-- -->/g, '').replace(/<[^>]+>/g, ' ').replace(/&#x27;|&apos;/g, "'").replace(/\s+/g, ' ')

describe('SimilarCasesView', () => {
  it('at or above the threshold: the count, the model, the horizon, the date range, history and forward apart', () => {
    const html = renderToString(<SimilarCasesView item={item()} />)
    const t = text(html)
    expect(t).toContain('Similar past cases (5-day)')
    expect(t).toContain('42 similar past cases')
    expect(t).toContain('graded 5-day past days: 310')
    expect(t).toMatch(/covering 05 Mar 2029 to 23 May 2031/)
    expect(t).toContain('Scored by swing_classifier v2, 5-day horizon')
    // Forward evidence is its own list, with its own count; the history never includes it.
    expect(html).toContain('data-testid="similar-cases-history"')
    expect(html).toContain('data-testid="similar-cases-forward"')
    expect(t).toContain('Our own finished live 5-day records for this stock (kept apart from the history above): 4 (3 reached the target, 1 hit the stop)')
  })

  it('below the threshold it says "Insufficient evidence" with the count and what is needed', () => {
    const t = text(renderToString(<SimilarCasesView item={item({ status: 'insufficient', headline: 'Insufficient evidence' }, { similar_cases: 12 })} />))
    expect(t).toContain('Insufficient evidence: 12 similar past cases found, 30 are needed before they are shown.')
  })

  it('below the threshold nothing is listed under "not shown": no situation, dates or live records', () => {
    const t = text(renderToString(<SimilarCasesView item={item({ status: 'insufficient', headline: 'Insufficient evidence' }, { similar_cases: 12 })} />))
    expect(t).not.toContain('market calm')
    expect(t).not.toContain('graded 5-day past days')
    expect(t).not.toContain('finished live 5-day records')
    expect(t).not.toContain('Scored by')
  })

  it('never shows a percentage, a rate, or calls the count proof or validation', () => {
    for (const it_ of [item(), item({ status: 'insufficient', headline: 'Insufficient evidence' }, { similar_cases: 12 })]) {
      const t = text(renderToString(<SimilarCasesView item={it_} />))
      expect(t).not.toMatch(/\d\s?%/)
      expect(t).not.toMatch(/hit rate|win rate|probability|likelihood|validated|guarantee/i)
      expect(t.replace('not proof that the model works', '').replace('not a chance of success', '')).not.toMatch(/\bproof\b|\bproves?\b|chance of/i)
    }
  })

  it('says so when it was not recorded, and for an unrecorded item shows no counts', () => {
    expect(text(renderToString(<SimilarCasesView item={undefined} />)).trim()).toBe('Similar past cases were not recorded for this idea.')
    const t = text(renderToString(<SimilarCasesView item={item({ recorded: false, status: 'not_recorded', headline: 'Similar past cases were not recorded for this idea.' }, { similar_cases: null })} />))
    expect(t).toContain('not recorded for this idea')
    expect(t).not.toContain('Market history')
  })
})

const dec = (over: Partial<BrainDecision> = {}): BrainDecision =>
  ({
    id: 7, run_id: 'run-sc', symbol: 'INFY', kind: 'idea', recommendation: ACTIONABLE, word: 'WATCH', reasons: ['r'],
    entry_low: null, entry_high: null, target: null, stop: null, qty: 0, horizon_days: 15, confidence: 0.6,
    honest_score: null, evidence_text: null, downgraded_from: null, downgrade_reason: null, overruled_word: null,
    overrule_reason: null, overruled_by: null, overruled_at: null, ...over,
  }) as BrainDecision

function card(d: BrainDecision, data?: SimilarCases): string {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  if (data) client.setQueryData(['beginner', 'similar-cases', 'run-sc'], data)
  return renderToString(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <LiveIdeaCard decision={d} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('on the idea card', () => {
  const data: SimilarCases = { run_id: 'run-sc', horizon_days: 5, min_cases: 30, items: { INFY: item() } }
  it('an idea card shows its own symbol\'s evidence from the run record', () => {
    const html = card(dec(), data)
    expect(html).toContain('data-part="similar-cases"')
    expect(text(html)).toContain('42 similar past cases')
  })
  it('an idea the run record does not name says it was not recorded', () => {
    const t = text(card(dec({ symbol: 'TCS' }), data))
    expect(t).toContain('Similar past cases were not recorded for this idea.')
  })
  it('a holding row has no similar-case section', () => {
    expect(card(dec({ kind: 'holding', word: 'HOLD' }), data)).not.toContain('data-part="similar-cases"')
  })
  it('no 10-day or 15-day wording appears in the section', () => {
    const t = text(card(dec(), data))
    const section = t.slice(t.indexOf('Similar past cases (5-day)'), t.indexOf('Similar past cases (5-day)') + 700)
    expect(section).not.toMatch(/10-day|15-day|10D|15D/)
  })
})

describe('compact line in the new-look tables', () => {
  it('reads "Similar past cases: N (5-day)" with the full evidence one tap away', () => {
    const t = text(renderToString(<SimilarCasesCompact item={item()} />))
    expect(t).toContain('Similar past cases: 42 (5-day)')
    expect(t).toContain('Market history')
  })
  it('says not enough, or not recorded, without any count when there is nothing to show', () => {
    expect(text(renderToString(<SimilarCasesCompact item={item({ status: 'insufficient' }, { similar_cases: 12 })} />)).trim()).toBe('Similar past cases: not enough to show')
    expect(text(renderToString(<SimilarCasesCompact item={undefined} />)).trim()).toBe('Similar past cases: not recorded')
  })
  it('the shared ideas table (Discover and Today) shows the line per idea from ONE run request, and not for a holding', () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    client.setQueryData(['beginner', 'similar-cases', 'run-sc'], { run_id: 'run-sc', horizon_days: 5, min_cases: 30, items: { INFY: item() } })
    const sorter = { key: null, dir: 'desc', toggle: () => {} } as never
    const html = renderToString(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <IdeasTable rows={[dec(), dec({ id: 8, symbol: 'TCS' })]} sorter={sorter} rankOf={() => 1} tierOf={() => undefined} withSimilar />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const t = text(html)
    expect(t).toContain('Similar past cases: 42 (5-day)')
    expect(t).toContain('Similar past cases: not recorded')
    expect(t.match(/Similar past cases: 42/g)).toHaveLength(1)
  })
})
