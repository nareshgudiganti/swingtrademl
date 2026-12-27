// V2-M05-T01 C1: the Evidence index page, drawn from cached (fictional) data, in the Observatory tests' style.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import type { EvidenceIndex as Data } from '../evidenceIndex'
import { skippedText } from '../evidenceIndex'
import EvidenceIndex from './EvidenceIndex'
import { visibleNav } from '../newMenu'
import { ADMIN_SECTION } from '../menu'
import appSource from '../TradeMindApp.tsx?raw'

const text = (html: string) =>
  html.replace(/<!-- -->/g, '').replace(/<[^>]+>/g, ' ').replace(/&#x27;|&apos;/g, "'").replace(/&amp;/g, '&').replace(/\s+/g, ' ')

function render(seed?: (c: QueryClient) => void): string {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  seed?.(client)
  return text(renderToString(<QueryClientProvider client={client}><MemoryRouter><EvidenceIndex /></MemoryRouter></QueryClientProvider>))
}

const demo: Data = {
  sections: [
    { id: 'verdicts', title: 'What the research has proved', state: 'ok', note: '', built: null, skipped_rows: 0, items: [
      { what: 'Demo claim: a made-up rule', when: 'Not recorded', period: '2023-01-01 to 2023-06-30', status: 'Not proven', where: 'docs/demo/protocol.md', note: 'Demo note' },
    ] },
    { id: 'ledger', title: 'Periods of data that have been looked at', state: 'not_recorded', note: 'Not recorded: the exposure ledger file is missing or empty on this server.', built: null, skipped_rows: 0, items: [] },
    { id: 'tools', title: 'Research tools and where their evidence is kept', state: 'ok', note: '', built: '2026-11-21', skipped_rows: 2, items: [
      { what: 'Demo tool', when: 'Not recorded', period: 'Not recorded', status: '', where: '', note: '' },
    ] },
  ],
  limits: ['Demo limit: this lists what is stored.'],
}

describe('Evidence index page', () => {
  it('shows each list with what, date, period, status and where, in plain words', () => {
    const html = render((c) => c.setQueryData(['evidence-index'], demo))
    for (const w of ['What it is', 'Date', 'Where it lives', 'Demo claim: a made-up rule', 'Not proven', 'docs/demo/protocol.md', 'Demo note', 'Index built 2026-11-21', 'Demo limit']) {
      expect(html).toContain(w)
    }
  })

  it('headed the ledger column as a note, so ledger text cannot read as a verdict', () => {
    const html = render((c) => c.setQueryData(['evidence-index'], { ...demo, sections: [{ ...demo.sections[0], id: 'ledger', state: 'ok' as const }] }))
    expect(html).toContain('What it decided (ledger note)')
    expect(html).not.toContain('Result or status')
  })

  it('says "Not recorded" for an empty cell and for a source that is missing', () => {
    const html = render((c) => c.setQueryData(['evidence-index'], demo))
    expect(html).toContain('Not recorded: the exposure ledger file is missing')
    expect((html.match(/Not recorded/g) ?? []).length).toBeGreaterThanOrEqual(5) // empty status and where, plus the others
  })

  it('names rows that could not be read instead of hiding them', () => {
    const html = render((c) => c.setQueryData(['evidence-index'], demo))
    expect(html).toContain('2 rows in the source file could not be read and are left out.')
    expect(skippedText(0)).toBe('')
    expect(skippedText(1)).toBe('1 row in the source file could not be read and is left out.')
  })

  it('shows a loading state while nothing has arrived', () => {
    expect(render()).toContain('Loading the evidence index')
  })

  it('has no run, add or approve button', () => {
    const html = renderToString(<QueryClientProvider client={(() => { const c = new QueryClient(); c.setQueryData(['evidence-index'], demo); return c })()}><MemoryRouter><EvidenceIndex /></MemoryRouter></QueryClientProvider>)
    expect(html).not.toMatch(/<button/)
  })
})

describe('Evidence index is owner only', () => {
  it('is in the owner menu and hidden from a non-owner', () => {
    expect(ADMIN_SECTION.pages.map((p) => p.to)).toContain('/trademind/evidence-index')
    const evidence = visibleNav(true).find((n) => n.id === 'evidence')!
    expect(evidence.pages.map((p) => p.to)).toContain('/trademind/evidence-index')
    const guest = visibleNav(false).find((n) => n.id === 'evidence')!
    expect(guest.pages.find((p) => p.to === '/trademind/evidence-index')?.ownerOnly).toBe(true)
  })

  it('the route sends a non-owner back', () => {
    expect(appSource).toMatch(/path="evidence-index" element=\{ownerConsole \? <EvidenceIndex \/> : <Navigate to="\/trademind" replace \/>\}/)
  })
})

describe('Evidence index links to the related research pages', () => {
  it('names the past test runs and the research journal in plain words', () => {
    const client = new QueryClient()
    const page = renderToString(<QueryClientProvider client={client}><MemoryRouter><EvidenceIndex /></MemoryRouter></QueryClientProvider>)
    expect(page).toContain('href="/trademind/evidence-index/runs"')
    expect(page).toContain('href="/trademind/research-journal"')
    expect(text(page)).toContain('Research journal: limits of our data and what past research noticed')
  })
})
