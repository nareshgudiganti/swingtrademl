// V2-M02-T05: the evidence timeline card, drawn from fictional data (no network).
import { renderToString } from 'react-dom/server'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'

import EvidenceTimelineCard, { EvidenceTimelineView } from './EvidenceTimelineCard'
import { basisText, cutoffParam, type EvidenceTimelineData, type TimelineEvent } from './evidenceTimeline'
import { api } from '../api/client'
import observatorySource from './pages/Observatory.tsx?raw'
import appSource from './TradeMindApp.tsx?raw'

const text = (html: string) =>
  html.replace(/<!-- -->/g, '').replace(/<[^>]+>/g, ' ').replace(/&#x27;|&apos;/g, "'").replace(/&amp;/g, '&').replace(/\s+/g, ' ').replace(/ :/g, ':')
const view = (q: Parameters<typeof EvidenceTimelineView>[0]['q']) => text(renderToString(<EvidenceTimelineView q={q} />))

const ev = (over: Partial<TimelineEvent>): TimelineEvent => ({
  session_date: '2026-11-18', known_at: '2026-11-18T16:30:00+05:30', kind: 'score', horizon_days: 5,
  source: 'score_ledger', trace: { table: 'score_ledger', id: 42 }, text: '5-day score 0.5000 (v1_scan, revision 1)', ...over,
})
// Deliberately NOT in date order: the card must keep the server's order.
const demo: EvidenceTimelineData = {
  security_id: 7,
  symbol: 'FICTO',
  basis: "today's view",
  book: 'paper',
  audience: 'owner',
  window: { since: '2026-10-01', until: '2026-11-18' },
  truncated: false,
  events: [
    ev({ text: 'third-day event' }),
    ev({ session_date: '2026-11-16', known_at: null, kind: 'brain_assessment', source: 'brain_horizon_decision',
      trace: { table: 'brain_horizon_decisions', id: 9, run_id: 'run-x' }, text: 'first-day event (time written: not in this read)' }),
    ev({ session_date: '2026-11-17', known_at: null, kind: 'renamed', horizon_days: null, source: 'symbol_history',
      trace: { from: 'OLDCO', to: 'FICTO' }, text: 'Renamed from OLDCO to FICTO (time written: not in this read)' }),
  ],
}

afterEach(() => vi.unstubAllGlobals())

describe('Evidence timeline card', () => {
  it('lists events in the order the server returned them', () => {
    const html = view({ data: demo })
    const at = ['third-day event', 'first-day event', 'Renamed from OLDCO'].map((s) => html.indexOf(s))
    expect(at.every((i) => i >= 0)).toBe(true)
    expect([...at].sort((a, b) => a - b)).toEqual(at)
  })

  it('shows date, recorded time, kind, time frame, source and the server text', () => {
    const html = view({ data: { ...demo, events: [demo.events[0]!] } })
    expect(html).toContain('18 Nov 2026')
    expect(html).toContain('Recorded at: 18 Nov 2026, 16:30 IST')
    expect(html).toContain('Score · 5-day')
    expect(html).toContain('From: Saved score history (score_ledger #42)')
    expect(html).toContain('third-day event')
    expect(html).toContain('FICTO (stock number 7)')
  })

  it('never invents a time or a time frame that was not stored', () => {
    const html = view({ data: { ...demo, events: [demo.events[2]!] } })
    expect(html).toContain('Recorded at: not available in this list')
    expect(html).not.toContain('IST')
    expect(html).not.toContain('-day')
    expect(html).toContain('Name change')
    expect(html).toContain('From: Symbol history')
  })

  it('never says a missing time was not stored: a Brain row has a stored time this list does not carry', () => {
    const html = view({ data: { ...demo, events: [demo.events[1]!] } })
    expect(html).toContain('Recorded at: not available in this list')
    expect(html).not.toContain('not stored')
  })

  it('an unknown kind or source is shown as its own word, not guessed', () => {
    const html = view({ data: { ...demo, events: [ev({ kind: 'new_kind', source: 'new_source', trace: {} })] } })
    expect(html).toContain('new kind')
    expect(html).toContain('From: new source')
    expect(html).not.toContain('#')
  })

  it("says which view this is: today's, or as known at a time", () => {
    expect(view({ data: demo })).toContain("Today's view")
    expect(view({ data: demo })).toContain('Corrections to an earlier score are listed only when you pick a time')
    const past = view({ data: { ...demo, basis: 'as known at 2026-11-18T17:00:00+05:30' } })
    expect(past).toContain('As known at 18 Nov 2026, 17:00 IST')
    expect(past).not.toContain("Today's view")
    expect(past).not.toContain('Corrections to an earlier score')
    expect(basisText('something else')).toBe('something else')
  })

  it('says when the list is cut short, and only then', () => {
    expect(view({ data: { ...demo, truncated: true } })).toContain('This list is cut short')
    expect(view({ data: demo })).not.toContain('cut short')
  })

  it('says when some text was hidden for safety', () => {
    expect(view({ data: { ...demo, redacted_fields: ['events[0].text'] } })).toContain('Some text is hidden for safety (1)')
    expect(view({ data: { ...demo, redacted_fields: [] } })).not.toContain('hidden for safety')
  })

  it('has empty, loading, unknown-stock and error states; a member sees nothing', () => {
    expect(view({ data: { ...demo, events: [] } })).toContain('No dated records were found between 01 Oct 2026 and 18 Nov 2026')
    expect(view({ data: null })).toContain('Nothing to show yet')
    expect(view({ isLoading: true })).toContain('Loading')
    expect(view({ error: { status: 404 } })).toContain('No timeline was found for that symbol')
    expect(view({ error: { status: 422 } })).toContain('That date and time cannot be used')
    expect(view({ error: { status: 500 } })).toContain('Could not load the timeline')
    expect(view({ error: { status: 403 } })).toBe('')
    expect(view({ error: { status: 401 } })).toBe('')
  })

  it('sends the chosen time as India time, and nothing when it is left empty', () => {
    expect(cutoffParam('')).toBeNull()
    expect(cutoffParam('2026-11-18T17:00')).toBe('2026-11-18T17:00:00+05:30')
  })

  it('calls the timeline route with the stock and, when given, the encoded cutoff', async () => {
    const urls: string[] = []
    vi.stubGlobal('fetch', vi.fn(async (url: string) => {
      urls.push(String(url))
      return new Response(JSON.stringify(demo), { status: 200, headers: { 'Content-Type': 'application/json' } })
    }))
    vi.stubGlobal('localStorage', { getItem: () => null, setItem: () => {}, removeItem: () => {} })
    await api.obsTimeline(7, null)
    await api.obsTimeline(7, '2026-11-18T17:00:00+05:30')
    expect(urls[0]).toMatch(/\/brain\/observatory\/timeline\?security_id=7$/)
    expect(urls[1]).toMatch(/timeline\?security_id=7&as_known_at=2026-11-18T17%3A00%3A00%2B05%3A30$/)
  })

  it('asks for a stock and an optional time, and requests nothing before the form is sent', () => {
    const fetch = vi.fn()
    vi.stubGlobal('fetch', fetch)
    const client = new QueryClient()
    const html = renderToString(<QueryClientProvider client={client}><EvidenceTimelineCard /></QueryClientProvider>)
    expect(text(html)).toContain('Timeline of evidence for one stock')
    expect(text(html)).toContain('Show timeline')
    expect(html).toContain('type="datetime-local"')
    expect(fetch).not.toHaveBeenCalled()
  })

  it('sits on the Observatory page, which only the owner can open', () => {
    expect(observatorySource).toContain('<EvidenceTimelineCard />')
    expect(appSource).toContain('path="observatory" element={ownerConsole ? <Observatory />')
  })
})
