// #688 Reports & charges panel: closed until opened, so the page makes no report read by itself.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import { GrowwReportsPanel } from './GrowwReports'

describe('GrowwReportsPanel', () => {
  it('shows only the toggle until it is opened', () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const html = renderToString(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <GrowwReportsPanel totals={null} />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    expect(html).toContain('Reports &amp; charges')
    expect(html).toContain('aria-expanded="false"')
    expect(html).not.toContain('report-cards')
    expect(client.getQueryCache().getAll().every((x) => x.state.fetchStatus === 'idle')).toBe(true)
  })
})
