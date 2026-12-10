// My Watchlist: a stock that changed its symbol after it was saved says "ABC is now XYZ (changed <date>)".
// The note comes from the server (symbol history by the stock's permanent id); the row keeps its read and links to
// the stock under its new symbol. A server that sends no note changes nothing.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import type { BrainRun, MyWatchlistItem } from '../api/types'
import { Row } from './pages/WatchlistNew'
import { renamedText, watchRows } from './watchlistRules'

const item = (symbol: string, over: Partial<MyWatchlistItem> = {}): MyWatchlistItem => ({
  symbol,
  name: `${symbol} Ltd`,
  added_at: '2026-10-01T05:00:00Z',
  removed_at: null,
  note: null,
  ...over,
})
const RENAMED = { old_symbol: 'OLDCO', new_symbol: 'NEWCO', changed_on: '2026-11-10' }

const html = (r: ReturnType<typeof watchRows>[number]) =>
  renderToString(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <table>
          <tbody>
            <Row r={r} busy={false} onRemove={() => {}} onAddBack={() => {}} />
          </tbody>
        </table>
      </MemoryRouter>
    </QueryClientProvider>,
  ).replace(/<!-- -->/g, '')

describe('the renamed note', () => {
  it('words it as "ABC is now XYZ (changed <date>)"', () => {
    expect(renamedText(RENAMED)).toBe('OLDCO is now NEWCO (changed 10 Nov 2026)')
  })

  it('shows on the row and links to the stock under its new symbol', () => {
    const [row] = watchRows([item('OLDCO', { renamed: RENAMED })], undefined)
    const out = html(row!)
    expect(out).toContain('data-testid="renamed-note"')
    expect(out).toContain('OLDCO is now NEWCO (changed 10 Nov 2026)')
    expect(out).toContain('href="/trademind/stock/NEWCO"')
    expect(out).toContain('OLDCO Ltd') // the company name is kept
  })

  it('shows nothing for a stock that never changed, or from a server that sends no note', () => {
    for (const over of [{ renamed: null }, {}]) {
      const [row] = watchRows([item('STEADY', over)], undefined)
      expect(html(row!)).not.toContain('renamed-note')
      expect(html(row!)).toContain('href="/trademind/stock/STEADY"')
    }
  })

  it('keeps the brain read: a decision made under the new symbol still belongs to the saved stock', () => {
    const run = {
      decisions: [{ symbol: 'NEWCO', kind: 'idea', word: 'WAIT', reasons: ['Wait.'], confidence: 0.5, stock_verdict: 'WAIT' }],
    } as unknown as BrainRun
    const [row] = watchRows([item('OLDCO', { renamed: RENAMED })], run)
    expect(row!.decision?.symbol).toBe('NEWCO')
    const [plain] = watchRows([item('OLDCO')], run)
    expect(plain!.decision).toBeNull() // without the note the old symbol finds nothing: the note is what links them
  })
})
