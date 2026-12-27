// V2-M05-T02: the research journal page, drawn from cached (fictional) data, in the Evidence index tests' style.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import { ADMIN_SECTION } from '../menu'
import { visibleNav } from '../newMenu'
import type { JournalEntry, ResearchJournal as Data } from '../researchJournal'
import { coverText, failedText, groups, headline, validityText } from '../researchJournal'
import appSource from '../TradeMindApp.tsx?raw'
import ResearchJournal from './ResearchJournal'

const text = (html: string) =>
  html.replace(/<!-- -->/g, '').replace(/<[^>]+>/g, ' ').replace(/&#x27;|&apos;/g, "'").replace(/&amp;/g, '&').replace(/\s+/g, ' ')

function html(data?: Data): string {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  if (data) client.setQueryData(['research-journal'], data)
  return renderToString(<QueryClientProvider client={client}><MemoryRouter><ResearchJournal /></MemoryRouter></QueryClientProvider>)
}

const note = (over: Partial<JournalEntry> = {}): JournalEntry => ({
  id: 'RJ-901', date: '2026-01-05', kind: 'limitation', text: 'Demo: some made-up prices are missing.', data: 'Demo prices',
  data_type: 'historical', period_from: '2024-01-01', period_to: '2024-06-30', validity: 'as_recorded', validity_note: '',
  sources: [{ path: 'docs/brain/DEMO.md', quote: 'Demo quoted words from a demo file.' }], valid: true, problems: [], withheld: false,
  ...over,
})

const demo: Data = {
  state: 'ok',
  note: '',
  entries: [
    note(),
    note({ id: 'RJ-902', kind: 'observation', text: 'Demo observation.', data_type: 'synthetic', period_from: null, period_to: null }),
    note({ id: 'RJ-903', text: 'Demo broken note.', valid: false, problems: ['Source file docs/brain/NOPE.md was not found on this server.'] }),
  ],
  counts: { observation: 1, limitation: 1, invalid: 1 },
  limits: ['Demo limit: not advice.'],
}

describe('Research journal page', () => {
  it('answers first, then shows each note with its data, date and quoted source', () => {
    const page = text(html(demo))
    const answer = page.indexOf('1 limit of our data and 1 thing observed in past research.')
    expect(answer).toBeGreaterThan(-1)
    expect(answer).toBeLessThan(page.indexOf('Demo: some made-up prices are missing.'))
    for (const w of ['Past market data · 2024-01-01 to 2024-06-30 · Demo prices', 'Made-up test data', 'Written down on 2026-01-05. Not checked again since.',
      'Where this comes from', 'Demo quoted words from a demo file.', 'docs/brain/DEMO.md', 'Demo limit']) {
      expect(page).toContain(w)
    }
  })

  it('shows a note that failed the checks, marked, with why, and apart from the others', () => {
    const page = text(html(demo))
    expect(page).toContain('1 note failed the checks. Do not rely on it.')
    expect(page).toContain('Failed the checks')
    expect(page).toContain('Demo broken note.')
    expect(page).toContain('docs/brain/NOPE.md was not found')
    expect(groups(demo.entries).map((g) => [g.id, g.items.length])).toEqual([['invalid', 1], ['limitation', 1], ['observation', 1]])
  })

  it('shows no data line for a withheld note', () => {
    const page = text(html({ ...demo, entries: [note({ text: 'Sealed demo.', data: '', sources: [], withheld: true })] }))
    expect(page).toContain('Sealed demo.')
    expect(page).not.toContain('Past market data')
    expect(page).not.toContain('Where this comes from')
  })

  it('says so when nothing is recorded', () => {
    const page = text(html({ ...demo, state: 'not_recorded', note: 'Not recorded: the journal has no records yet.', entries: [] }))
    expect(page).toContain('Not recorded: the journal has no records yet.')
    expect(page).not.toContain('thing observed')
  })

  it('shows a loading state while nothing has arrived', () => {
    expect(text(html())).toContain('Loading the research journal')
  })

  it('has nothing to press that would add, edit or run anything', () => {
    expect(html(demo)).not.toMatch(/<(button|input|textarea|form)/)
  })

  it('words counts and statuses plainly', () => {
    expect(headline({ observation: 2, limitation: 5, invalid: 0 })).toBe('5 limits of our data and 2 things observed in past research.')
    expect(failedText(0)).toBe('')
    expect(validityText(note({ validity: 'withdrawn', validity_note: 'Demo reason.' }))).toBe('Withdrawn. Written down on 2026-01-05. Demo reason.')
    expect(coverText(note({ data_type: '' }))).toContain('Kind of data not recorded')
  })
})

describe('Research journal is owner only', () => {
  it('sits beside the Evidence index in the owner menu and is owner only in the new menu', () => {
    const pages = ADMIN_SECTION.pages.map((p) => p.to)
    expect(pages.indexOf('/trademind/research-journal')).toBe(pages.indexOf('/trademind/evidence-index') + 1)
    const guest = visibleNav(false).find((n) => n.id === 'evidence')!
    expect(guest.pages.find((p) => p.to === '/trademind/research-journal')?.ownerOnly).toBe(true)
  })

  it('the route sends a non-owner back', () => {
    expect(appSource).toMatch(/path="research-journal" element=\{ownerConsole \? <ResearchJournal \/> : <Navigate to="\/trademind" replace \/>\}/)
  })
})

describe('Research journal links to the related research page', () => {
  it('leads to the Evidence index in plain words, even before the notes have loaded', () => {
    for (const page of [html(), html(demo)]) {
      expect(page).toContain('href="/trademind/evidence-index"')
      expect(text(page)).toContain('Evidence index: what the research has proved and stored')
    }
  })
})
