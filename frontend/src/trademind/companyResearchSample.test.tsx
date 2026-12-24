// V2-M06-T06: the sample company research sections are labelled made-up, attribute every fact to a source with
// dates, show "Out of date" and "Not recorded" plainly, and appear for the owner only.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import type { CompanyResearchSample as Sample, CompanyView } from '../api/types'
import { CompanyTab } from './CompanyTab'

const sample: Sample = {
  sample: true,
  company: 'ZZDEMO',
  as_of: '2026-12-24',
  notice: 'Sample data only. ZZDEMO is a made-up company and everything in this section is made-up.',
  sections: [
    {
      id: 'filings',
      title: 'Filings history',
      state: 'ok',
      note: null,
      facts: [
        {
          id: 'sample_filings:2',
          text: 'Shareholding pattern filed (made-up)',
          source_name: 'Sample company filings (made-up)',
          published_at: '2026-12-10T11:00:00+05:30',
          collected_at: '2026-12-11T19:00:00+05:30',
          permission: 'Permission to use: not checked yet',
        },
      ],
    },
    {
      id: 'ratios',
      title: 'Key numbers',
      state: 'out_of_date',
      note: null,
      facts: [
        {
          id: 'sample_ratios:1',
          text: 'Borrowed money was 0.4 times (made-up)',
          source_name: 'Sample ratio sheet (made-up)',
          published_at: '2026-05-20T10:00:00+05:30',
          collected_at: '2026-05-20T19:00:00+05:30',
          permission: 'Permission to use: not checked yet',
        },
      ],
    },
    { id: 'news', title: 'News about the company', state: 'not_recorded', note: 'No item with a known publish time.', facts: [] },
  ],
}

const block = { state: 'not_available' as const, source: 'NSE', as_of: null }
const company: CompanyView = {
  symbol: 'KEI',
  headline: null,
  price_position: { ...block, text: null },
  ownership: { ...block, text: null },
  announcements: { ...block, items: [] },
  results: block,
  coming_soon: ['News about the company'],
  note: 'Note.',
}

function render({ owner, data }: { owner: boolean; data?: Sample }) {
  const client = new QueryClient()
  client.setQueryData(['company', 'KEI'], company)
  client.setQueryData(['plan'], { can_manage_plans: owner, unrestricted: true, features: [] })
  if (data) client.setQueryData(['company-research-sample'], data)
  return renderToString(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <CompanyTab symbol="KEI" />
      </MemoryRouter>
    </QueryClientProvider>,
  ).replace(/<!-- -->/g, '')
}

describe('Company research sample', () => {
  it('shows each fact with its source and dates, labelled made-up', () => {
    const html = render({ owner: true, data: sample })
    expect(html).toContain('data-testid="company-research"')
    expect(html).toContain('Sample data only')
    expect(html).toContain('Source: Sample company filings (made-up) · published 10 Dec 2026 · collected 11 Dec 2026')
    expect(html).toContain('Permission to use: not checked yet')
  })

  it('says Out of date and Not recorded instead of guessing', () => {
    const html = render({ owner: true, data: sample })
    expect(html).toMatch(/data-testid="research-ratios" data-state="out_of_date".*Out of date/)
    const news = html.slice(html.indexOf('data-testid="research-news"'))
    expect(news).toContain('Not recorded')
    expect(news).toContain('No item with a known publish time.')
    expect(news).not.toContain('research-fact')
  })

  it('anyone but the owner sees only the existing not-available tab, even with data cached', () => {
    const html = render({ owner: false, data: sample })
    expect(html).not.toContain('company-research')
    expect(html).not.toContain('made-up')
    expect(html).toContain('Not available yet.')
    expect(html).toContain('Coming soon')
  })

  it('before the sample arrives it says loading, with no facts', () => {
    const html = render({ owner: true })
    expect(html).toContain('Company research (sample)')
    expect(html).not.toContain('research-fact')
  })
})
