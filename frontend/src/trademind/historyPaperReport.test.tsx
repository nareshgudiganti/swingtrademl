// The finished-trades report (#852) on the new-look History page, and its file download. Fictional data.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { api } from '../api/client'
import HistoryNew from './pages/HistoryNew'

const plan = (features: string[], unrestricted = false) => ({
  plan: unrestricted ? 'owner' : 'pro', unrestricted, can_manage_plans: unrestricted, can_see_real_account: false,
  plans_enabled: true, brain_enabled: true, previewing: false, features, limits: {},
})
function draw(p: ReturnType<typeof plan>, owner: boolean): string {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  qc.setQueryData(['plan'], p)
  return renderToString(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <HistoryNew owner={owner} />
      </MemoryRouter>
    </QueryClientProvider>,
  ).replace(/<!-- -->/g, '')
}
const count = (html: string) => html.split('Finished trades by period').length - 1

describe('new-look History page: finished trades by period', () => {
  it('shows the card to the owner, once', () => {
    expect(count(draw(plan([], true), true))).toBe(1)
  })
  it('shows it to a member whose plan allows the report', () => {
    expect(count(draw(plan(['bot_performance']), false))).toBe(1)
  })
  it('does not ask a member whose plan lacks it', () => {
    expect(count(draw(plan(['trademind']), false))).toBe(0)
  })
  it('has the download button', () => {
    expect(draw(plan([], true), true)).toContain('paper-report-download')
  })
})

describe('the CSV download', () => {
  afterEach(() => vi.unstubAllGlobals())
  it('keeps the server\'s byte-order mark (byte-identical to what the server sent)', async () => {
    const bytes = new Uint8Array([0xef, 0xbb, 0xbf, ...new TextEncoder().encode('Period,Trades\n2026-12,3\n')])
    vi.stubGlobal('fetch', vi.fn(async () => new Response(bytes, { status: 200, headers: { 'content-type': 'text/csv; charset=utf-8' } })))
    const file = await api.paperReportCsv({ period: 'month' })
    expect(file).toBeInstanceOf(Blob)
    const got = new Uint8Array(await file.arrayBuffer())
    expect(Array.from(got.slice(0, 3))).toEqual([0xef, 0xbb, 0xbf])
    expect(got.length).toBe(bytes.length)
  })
  it('a refused download still raises the server\'s reason', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ detail: 'Not in your plan.' }), { status: 403 })))
    await expect(api.paperReportCsv({ period: 'month' })).rejects.toThrow('Not in your plan.')
  })
})
