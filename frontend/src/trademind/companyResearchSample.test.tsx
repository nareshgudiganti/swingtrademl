// V2-M06-T06: the sample company research sections are labelled made-up, attribute every fact to a source with
// dates, show "Out of date" and "Not recorded" plainly, and appear for the owner only.
import { QueryClient, QueryClientProvider, QueryObserver } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { api } from '../api/client'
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

function render({ owner, data, client = new QueryClient() }: { owner: boolean; data?: Sample; client?: QueryClient }) {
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

/** Renders the tab, then mounts the sample query with the component's own options, as the browser would.
 * (These tests run without a DOM, where rendering alone never starts a request.) */
function requestsMadeFor(owner: boolean) {
  const spy = vi.spyOn(api, 'companyResearchSample').mockResolvedValue(sample)
  const client = new QueryClient()
  render({ owner, client })
  const query = client.getQueryCache().find({ queryKey: ['company-research-sample'] })
  expect(query).toBeDefined()
  const stop = new QueryObserver(client, query!.options as ConstructorParameters<typeof QueryObserver>[1]).subscribe(() => {})
  stop()
  return spy
}

describe('Company research sample', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('asks the server for the sample for the owner only', () => {
    expect(requestsMadeFor(true)).toHaveBeenCalledTimes(1)
    vi.restoreAllMocks()
    expect(requestsMadeFor(false)).not.toHaveBeenCalled()
  })

  it('for the owner, the real Coming soon cards come before the made-up preview', () => {
    const html = render({ owner: true, data: sample })
    const real = html.indexOf('data-testid="company-soon"')
    const preview = html.indexOf('data-testid="company-research"')
    expect(real).toBeGreaterThan(-1)
    expect(preview).toBeGreaterThan(real)
    expect(html.slice(real, preview)).toContain('News about the company')
    expect(html.slice(preview)).toContain('Preview with made-up data: how these sections will look')
  })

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
    expect(html).toContain('Preview with made-up data: how these sections will look')
    expect(html).not.toContain('research-fact')
  })
})
