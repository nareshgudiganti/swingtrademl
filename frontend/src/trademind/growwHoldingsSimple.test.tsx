// #715: the Groww owner's page is holdings + the app's view of each, nothing else.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import type { WatchTracker, WatchTrackerItem } from '../api/types'
import { GrowwHoldingsSimple, HoldingPopup, doText, nextSort, noScoreText, sortRows } from './GrowwHoldingsSimple'

const item = (symbol: string, over: Partial<WatchTrackerItem> = {}): WatchTrackerItem =>
  ({
    symbol,
    name: `${symbol} Ltd`,
    added_at: '2026-11-24T05:00:00Z',
    note: null,
    buy_price: 500,
    bought_on: '2026-11-24',
    quantity: 10,
    invested: 5000,
    profit_amount: 200,
    entry_price: 500,
    entry_source: 'your_price',
    last_price: 520,
    return_pct: 4,
    today_pct: 0.5,
    days_done: 8,
    day_number: 9,
    score_today: 84,
    score_prev: 82,
    score_delta: 2,
    score_first: 80,
    scores: [],
    closes: [],
    state: 'ok',
    source: 'groww',
    held_state: 'held',
    groww_synced_at: '2026-12-04T10:05:00Z',
    pending_sale_qty: null,
    action: { kind: 'hold', shares: 0, reason: 'Inside the stop and the target' },
    brain_review: { word: 'HOLD', reasons: [], session_date: '2026-12-04', market_mode: 'NORMAL' },
    ...over,
  }) as WatchTrackerItem

const data = (items: WatchTrackerItem[]): WatchTracker => ({
  as_of: '2026-12-04',
  horizon_days: 15,
  items,
  groww: {
    configured: true,
    last_success_at: '2026-12-04T10:05:00Z',
    last_status: 'complete',
    last_attempt_at: '2026-12-04T10:05:00Z',
    last_sync_id: 3,
  },
})

const render = (d: WatchTracker) =>
  renderToString(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <GrowwHoldingsSimple data={d} />
      </MemoryRouter>
    </QueryClientProvider>,
  ).replace(/<!-- -->/g, '')

describe('simple Groww holdings page (#715)', () => {
  it('shows each held stock with shares, avg buy, now, profit, our score, the Brain word and what to do', () => {
    const html = render(
      data([
        item('ALPHA'),
        item('GAMMA', {
          action: { kind: 'sell_all', shares: 10, reason: 'Below the -4% stop' },
          brain_review: { word: 'EXIT', reasons: [], session_date: '2026-12-04', market_mode: 'NORMAL' },
        }),
      ]),
    )
    for (const head of ['Stock', 'Shares', 'Avg buy', 'Now', 'Profit', 'Our score', 'Brain', 'What to do']) {
      expect(html).toContain(`>${head}<span`)
    }
    expect(html).toContain('data-testid="simple-ALPHA"')
    expect(html).toContain('>84</b>')
    expect(html).toContain('>HOLD</td>')
    expect(html).toContain('>EXIT</td>')
    expect(html).toContain('data-testid="groww-strip"') // Refresh stays
  })

  it('leaves out sold stocks and everything else (no activity, reports, reconciliation or sold records)', () => {
    const html = render(data([item('ALPHA'), item('SOLD', { held_state: 'not_held', quantity: 0, action: null })]))
    expect(html).not.toContain('simple-SOLD')
    for (const gone of ['Trade Activity', 'Reports', 'Check against Groww', 'Sold records', 'groww-matching']) {
      expect(html).not.toContain(gone)
    }
  })

  it('says why a stock has no score, never 0', () => {
    const base = { score_today: null, action: null } as Partial<WatchTrackerItem>
    expect(noScoreText(item('A', { ...base, security_unresolved: true }))).toBe('Stock not matched')
    expect(noScoreText(item('B', { ...base, score_state: 'not_in_coverage' } as Partial<WatchTrackerItem>))).toBe(
      'Not in research coverage',
    )
    expect(doText(item('C', base))).toBe('No score yet')
    expect(noScoreText(item('D'))).toBeNull()
  })

  it('tells the owner to press Refresh when nothing is held yet', () => {
    expect(render(data([]))).toContain('No Groww holdings yet. Press Refresh to bring them in.')
  })

  it('opens no details until a stock is clicked; the popup shows them', () => {
    expect(render(data([item('ALPHA')]))).not.toContain('holding-popup')
    const html = renderToString(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <HoldingPopup k={item('ALPHA')} onClose={() => {}} />
        </MemoryRouter>
      </QueryClientProvider>,
    ).replace(/<!-- -->/g, '')
    expect(html).toContain('role="dialog"')
    expect(html).toContain('What to do: ')
    expect(html).toContain('Brain: HOLD')
  })

  it('shows invested, current value, today and total profit above the table', () => {
    const totals = { price_date: '2026-12-04', invested: 5000, value: 5200, pnl: 200, pnl_pct: 4, priced: 1, older_price: 0, no_price: 0 }
    const html = render({ ...data([item('ALPHA')]), totals })
    for (const text of ['>Invested<', '>Current value<', '>Today<', '>Total profit<', '₹5,000', '₹5,200', 'Valued at the 4 Dec close.']) {
      expect(html).toContain(text)
    }
  })

  it('shows a dash, never zero, when nothing has a closing price', () => {
    const totals = { price_date: null, invested: null, value: null, pnl: null, pnl_pct: null, priced: 0, older_price: 0, no_price: 1 }
    const html = render({ ...data([item('ALPHA', { last_price: null, profit_amount: null, today_pct: null })]), totals })
    expect(html).toContain('No closing prices yet.')
    expect(html).not.toContain('₹0')
  })

  it('the popup lists what Groww says, leaving out empty special groups', () => {
    const groww_details = {
      isin: 'INE000A01011', symbol: 'ALPHA', quantity: 10, average_price: 500, demat_free_quantity: 8, t1_quantity: 2,
      pledge_quantity: 0, repledge_quantity: 0, demat_locked_quantity: 0, groww_locked_quantity: 0,
      active_demat_transfer_quantity: 0, corporate_action_additional_quantity: 0, exchanges: ['NSE'],
      trades: [{ side: 'BUY' as const, quantity: 2, price: 501, at: '2026-12-04T10:07:00+05:30' }],
    }
    const html = renderToString(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <HoldingPopup k={item('ALPHA', { groww_details })} onClose={() => {}} />
        </MemoryRouter>
      </QueryClientProvider>,
    ).replace(/<!-- -->/g, '')
    for (const text of ['From Groww', 'ISIN INE000A01011', 'Free to sell', 'Bought, not yet delivered', 'Bought 2 at', '10:07']) {
      expect(html).toContain(text)
    }
    expect(html).not.toContain('Pledged')
  })

  it('shows which day of holding today is, and says when the buy date is not known', () => {
    const html = render(data([item('ALPHA', { held_since: '2026-11-25', held_day: 8 }), item('BETA')]))
    expect(html).toContain('>Day held<span')
    expect(html).toContain('>Day 8</b>')
    expect(html).toContain('Not known')
  })

  it('never says Hold for a stock that has no price', () => {
    const k = item('ALPHA', { last_price: null, profit_amount: null, score_today: null })
    expect(doText(k)).toBe('No price: check in Groww')
    expect(render(data([k]))).not.toContain('>Hold<')
  })

  it('shows the Groww report close, with its date, where the app has no price, and still gives no advice', () => {
    const k = item('ALPHA', { last_price: null, profit_amount: null, return_pct: null, report_price: 530, report_price_date: '2026-12-04' })
    const html = render(data([k]))
    for (const text of ['₹530', 'Groww, 4 Dec', '₹5,300', 'Valued from your Groww report', 'No price: check in Groww']) {
      expect(html).toContain(text)
    }
  })

  it('sorts by any column, keeping empty values at the bottom, and reverses on a second click', () => {
    const rows = [item('BETA', { quantity: 5, held_day: 3 }), item('ALPHA', { quantity: 20 }), item('GAMMA', { quantity: 1, held_day: 9 })]
    const names = (r: WatchTrackerItem[]) => r.map((x) => x.symbol)
    expect(names(sortRows(rows, null))).toEqual(['BETA', 'ALPHA', 'GAMMA'])
    expect(names(sortRows(rows, { key: 'stock', dir: 'asc' }))).toEqual(['ALPHA', 'BETA', 'GAMMA'])
    expect(names(sortRows(rows, { key: 'shares', dir: 'desc' }))).toEqual(['ALPHA', 'BETA', 'GAMMA'])
    expect(names(sortRows(rows, { key: 'day', dir: 'asc' }))).toEqual(['BETA', 'GAMMA', 'ALPHA'])
    expect(names(sortRows(rows, { key: 'day', dir: 'desc' }))).toEqual(['GAMMA', 'BETA', 'ALPHA'])
    expect(nextSort(null, 'profit', true)).toEqual({ key: 'profit', dir: 'desc' })
    expect(nextSort({ key: 'profit', dir: 'desc' }, 'profit', true)).toEqual({ key: 'profit', dir: 'asc' })
  })
})
