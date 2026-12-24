// V2-M02-T04 D2: the evidence report card, drawn from fictional data (no network).
import { renderToString } from 'react-dom/server'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it } from 'vitest'

import EvidenceReportCard, { EvidenceReportView } from './EvidenceReportCard'
import { stateText, type EvidenceReportData } from './evidenceReport'
import observatorySource from './pages/Observatory.tsx?raw'

const text = (html: string) =>
  html.replace(/<!-- -->/g, '').replace(/<[^>]+>/g, ' ').replace(/&#x27;|&apos;/g, "'").replace(/&amp;/g, '&').replace(/\s+/g, ' ').replace(/ :/g, ':')
const view = (q: Parameters<typeof EvidenceReportView>[0]['q']) => text(renderToString(<EvidenceReportView q={q} />))

const src = (source: string, state: string, extra: Partial<EvidenceReportData['sources'][0]> = {}) => ({
  source, state, as_of: null, detail: '', trace: [], ...extra,
})
const demo: EvidenceReportData = {
  security_id: 1,
  session_date: '2026-11-18',
  horizon_days: 5,
  as_known_at: null,
  basis: "today's view of that session: rows written later are included",
  sources: [
    src('ledger', 'present', { as_of: '2026-11-18T11:00:00+00:00', detail: 'A scored ledger row is stored for this session.', trace: [{ table: 'score_ledger', key: 42, time: '2026-11-18T11:00:00+00:00', time_kind: 'written_at' }] }),
    src('brain_decision', 'missing', { detail: 'Not recorded: no finished paper run decided this stock.' }),
    src('horizon_record', 'stale', { as_of: '2026-11-17T11:00:00+00:00', detail: 'Only an older record.' }),
    src('daily_bar', 'unavailable', { detail: 'No price instrument for this stock.' }),
    src('watchlist_snapshot', 'missing'),
  ],
  contradictions: [{ kind: 'revisions_differ', between: 'ledger_revisions', horizon_days: 5, ledger_score: 0.5, other_score: 0.6, detail: 'v1_scan: revision 1 stored 0.5; revision 2 stored 0.6' }],
  skipped_comparisons: ['Ledger vs stock read: skipped because no stock read exists for this day.'],
}

describe('Evidence report card', () => {
  it('shows the four states in plain words and the source and time', () => {
    const html = view({ data: demo })
    expect(html).toContain('Saved score history: Recorded')
    expect(html).toContain("The brain's decision: Not recorded")
    expect(html).toContain('Out of date')
    expect(html).toContain('Could not be checked')
    expect(html).toContain('From score_ledger #42')
    expect(html).toContain('18 Nov 2026')
    expect(html).toContain('IST')
    expect(html).toContain("today's view")
  })

  it('a missing source says "Not recorded" with no time and no invented number', () => {
    const html = view({ data: { ...demo, sources: [src('watchlist_snapshot', 'missing')], contradictions: [], skipped_comparisons: [] } })
    expect(html).toContain("The day's watchlist: Not recorded")
    expect(html).not.toContain('latest time')
    expect(html).not.toMatch(/\d+\.\d+%/)
  })

  it('shows contradictions in plain English and skipped checks with their reason, never as passes', () => {
    const html = view({ data: demo })
    expect(html).toContain('Two saved versions of the same score disagree')
    expect(html).toContain('revision 1 stored 0.5; revision 2 stored 0.6')
    expect(html).toContain('A skipped check is not a pass')
    expect(html).toContain('skipped because no stock read exists for this day')
    expect(html).not.toMatch(/Passed|All checks/)
  })

  it('says plainly when nothing disagrees and nothing was skipped', () => {
    const html = view({ data: { ...demo, contradictions: [], skipped_comparisons: [] } })
    expect(html).toContain('None found among the records that could be compared')
    expect(html).toContain('No check was skipped')
  })

  it('an unknown state word is never shown as recorded', () => {
    expect(stateText('whatever')).toBe('Could not be checked')
    expect(stateText('present')).toBe('Recorded')
  })

  it('has loading, empty and error states; a 403 hides the report', () => {
    expect(view({ isLoading: true })).toContain('Loading')
    expect(view({ data: null })).toContain('Nothing to show yet')
    expect(view({ data: { ...demo, sources: [] } })).toContain('No records were listed')
    expect(view({ error: { status: 500 } })).toContain('Could not load the evidence report')
    expect(view({ error: { status: 403 } })).toBe('')
  })

  it('the card asks for a stock and a day, and the Observatory page includes it', () => {
    const client = new QueryClient()
    const html = text(renderToString(<QueryClientProvider client={client}><EvidenceReportCard /></QueryClientProvider>))
    expect(html).toContain('Evidence report for one stock and day')
    expect(html).toContain('Show report')
    expect(observatorySource).toContain('<EvidenceReportCard />')
  })
})
