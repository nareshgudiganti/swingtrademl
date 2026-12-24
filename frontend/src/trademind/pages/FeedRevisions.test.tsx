import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'

import type { FeedRevisionRun, FeedRevisions } from '../jobs'
import Jobs, { FeedRevisionsCard } from './Jobs'

vi.mock('../../api/client', () => ({
  api: { adminJobs: vi.fn(), adminIngest: vi.fn(), adminScanSummary: vi.fn(), adminFeedRevisions: vi.fn() },
}))

const feeds = (counts: (number | null)[]) =>
  ['delivery', 'institutional_flows', 'upcoming_events', 'restrictions'].map((key, i) => ({
    key,
    label: `Label ${key}`,
    count: counts[i] ?? null,
  }))

const run = (over: Partial<FeedRevisionRun> = {}): FeedRevisionRun => ({
  job_id: 'daily_market_feeds',
  name: 'NSE evening files',
  finished_at: '2026-12-23T13:50:00Z', // 19:20 IST
  recorded: true,
  total: 3,
  summary: 'NSE sent a different value for 3 stored feed row(s); the first stored value was kept (nothing was changed).',
  feeds: feeds([null, 1, 2, 0]),
  ...over,
})

const card = (data: FeedRevisions) => renderToStaticMarkup(<FeedRevisionsCard data={data} />)

describe('FeedRevisionsCard', () => {
  it('shows each feed count and when the run finished, in India time', () => {
    const html = card({ runs_available: true, runs: [run()] })
    expect(html).toContain('NSE evening files')
    expect(html).toContain('19:20')
    expect(html).toContain('different value for 3 stored feed row(s)')
    expect(html).toContain('data-feed="upcoming_events"><td class="tm-wrap">Label upcoming_events</td><td>2</td>')
    expect(html).toContain('data-feed="restrictions"><td class="tm-wrap">Label restrictions</td><td>0</td>')
  })

  it('never shows an unchecked feed as zero, and says older counts are not kept', () => {
    const html = card({ runs_available: true, runs: [run()] })
    expect(html).toContain('data-feed="delivery"><td class="tm-wrap">Label delivery</td><td>Not checked</td>')
    expect(html).toContain('Older counts are not kept')
    expect(html).toContain('Bulk and block deals cannot be checked')
  })

  it('says not recorded when a run left no counts', () => {
    const html = card({
      runs_available: true,
      runs: [run({ recorded: false, total: null, summary: null, finished_at: null, feeds: feeds([]) })],
    })
    expect(html).toContain('Not recorded')
    expect(html).not.toContain('<table')
  })

  it('says none when everything compared matched, and nothing to compare when nothing was', () => {
    const none = card({ runs_available: true, runs: [run({ total: 0, summary: null, feeds: feeds([null, 0, 0, 0]) })] })
    expect(none).toContain('No different values in the rows compared')
    const empty = card({ runs_available: true, runs: [run({ total: null, summary: null, feeds: feeds([]) })] })
    expect(empty).toContain('Nothing could be compared')
    expect(empty).not.toContain('No different values')
  })

  it('says so when the run records cannot be read', () => {
    const html = card({ runs_available: false, runs: [] })
    expect(html).toContain('Could not read the last-run records')
    expect(html).not.toContain('Not recorded')
  })
})

describe('Jobs page', () => {
  it('includes the card when the counts have loaded', () => {
    const client = new QueryClient()
    client.setQueryData(['admin-jobs-feed-revisions'], { runs_available: true, runs: [run()] })
    const html = renderToStaticMarkup(
      <QueryClientProvider client={client}>
        <Jobs />
      </QueryClientProvider>,
    )
    expect(html).toContain('NSE files: changed values')
  })
})
