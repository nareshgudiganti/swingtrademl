// #382 S1: a favourite shows what is actually true about it (prices, history, score), in plain English,
// never a trade word and never a rank among the brain's ideas.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import type { FavouriteState, FavouriteStateName, MyWatchlistItem } from '../api/types'
import { Row } from './pages/WatchlistNew'
import { FAVOURITE_LABEL, favouritePoints, rowsFor, watchRows } from './watchlistRules'

const NAMES: FavouriteStateName[] = [
  'not_a_share',
  'waiting_for_data',
  'insufficient_history',
  'stale_data',
  'unsupported_model',
  'could_not_score',
  'waiting_for_scan',
  'analyzed',
]

const fav = (state: FavouriteStateName, over: Partial<FavouriteState> = {}): FavouriteState => ({
  state,
  text: `text for ${state}`,
  as_of: null,
  score: null,
  model: null,
  horizon_days: null,
  bars: 300,
  bars_needed: 260,
  last_bar: '2026-12-04',
  identity_pending: false,
  ...over,
})

const item = (symbol: string, favourite?: FavouriteState | null, over: Partial<MyWatchlistItem> = {}): MyWatchlistItem => ({
  symbol,
  name: `${symbol} Ltd`,
  added_at: '2026-12-01T05:00:00Z',
  removed_at: null,
  note: null,
  favourite,
  ...over,
})

function only(items: MyWatchlistItem[]): ReturnType<typeof watchRows>[number] {
  const rows = watchRows(items, undefined)
  if (rows.length !== 1) throw new Error('expected one row')
  return rows[0] as ReturnType<typeof watchRows>[number]
}

function html(r: ReturnType<typeof watchRows>[number]): string {
  return renderToString(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <table>
          <tbody>
            <Row r={r} busy={false} onRemove={() => {}} onAddBack={() => {}} />
          </tbody>
        </table>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('favourite states on My Watchlist', () => {
  it('has a short plain label for every state', () => {
    for (const n of NAMES) expect(FAVOURITE_LABEL[n].length).toBeGreaterThan(2)
    expect(Object.keys(FAVOURITE_LABEL).sort()).toEqual([...NAMES].sort())
  })

  it.each(NAMES)('shows the server text for %s when the brain did not check the stock', (state) => {
    const row = only([item('KALYAN', fav(state))])
    expect(row.waitingFor).toBe(`text for ${state}`)
    const out = html(row)
    expect(out).toContain(`data-state="${state}"`)
    expect(out).toContain(FAVOURITE_LABEL[state])
    expect(out).toContain(`text for ${state}`)
    expect(out).not.toContain('Not checked')
  })

  it('never uses trade wording or a rank for a favourite', () => {
    const analyzed = fav('analyzed', { score: 0.62, as_of: '2026-12-04', text: 'Score 62 from the 4 Dec close. A score is not a buy signal.' })
    const row = only([item('KALYAN', analyzed)])
    expect(row.rank).toBeNull()
    expect(row.word).toBeNull()
    const out = html(row)
    expect(out).not.toMatch(/>(TRADE|BUY|WATCH|WAIT|AVOID)</)
    expect(out).not.toContain('#1 of')
    expect(out).toContain('<b>62</b>')
  })

  it('shows a dash, not a number, when the favourite has no score', () => {
    const row = only([item('NEWCO', fav('insufficient_history'))])
    expect(favouritePoints(row.favourite)).toBeNull()
    expect(html(row)).toContain('<b>—</b>')
  })

  it('keeps the old "not checked" wording for a server that sends no state', () => {
    const row = only([item('OLDSRV')])
    expect(row.favourite).toBeNull()
    expect(html(row)).toContain('Not checked')
  })

  it('says identity is pending without changing the state', () => {
    const row = only([item('PEND', fav('waiting_for_scan', { identity_pending: true }))])
    const out = html(row)
    expect(out).toContain('Identity check pending.')
    expect(out).toContain('data-state="waiting_for_scan"')
  })

  it('gives a removed stock no state', () => {
    const rows = watchRows([item('GONE', fav('analyzed', { score: 0.5 }), { removed_at: '2026-12-02T05:00:00Z' })], undefined)
    expect(rows[0]?.favourite).toBeNull()
    expect(rowsFor(rows, 'removed')).toHaveLength(1)
  })
})
