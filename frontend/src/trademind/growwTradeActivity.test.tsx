// #687 Trade Activity words and screen: plain English, IST, no invented clock time for date-only trades.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import GrowwTradeActivity from './GrowwTradeActivity'
import { buyDateText, importSummary, linkText, tradeWhen } from './growwTradeRules'
import type { ImportResult } from './growwTradeTypes'

describe('trade activity words', () => {
  it('shows a date-only trade without a made-up time', () => {
    expect(tradeWhen({ traded_at: null, trade_date: '2026-11-17' })).toBe('17 Nov (time not in the report)')
  })
  it('shows a timed trade in IST', () => {
    expect(tradeWhen({ traded_at: '2026-11-17T10:00:00+05:30', trade_date: '2026-11-17' })).toBe('17 Nov, 10:00 IST')
  })
  it('names the three advice states and gives the reason when not linked', () => {
    expect(linkText({ state: 'linked', reason: null, text: null })).toEqual({ label: "Followed the app's advice", reason: null })
    expect(linkText({ state: 'unlinked', reason: 'expired', text: 'Too old.' })).toEqual({ label: 'Your own pick', reason: 'Too old.' })
    expect(linkText({ state: 'unresolved', reason: 'existing_lot', text: 'Not enough.' }).label).toBe("Can't tell")
    expect(linkText(null).label).toBe('—')
  })
  it('summarises the preview and the result with the same words', () => {
    const r = { total: 7, counts: { new: 3, already_present: 2, unresolved: 1, invalid: 1 } }
    expect(importSummary(r, false)).toBe('7 rows in the file: 3 to add, 2 already here, 1 not sure, 1 could not be read.')
    expect(importSummary(r, true)).toContain('3 added')
  })
  it('keeps an unknown buy date and the paused time exit visible', () => {
    const b: ImportResult['buy_dates'][number] = { symbol: 'ALPHA', state: 'incomplete', date: null }
    expect(buyDateText(b, false)).toContain('time exit stays paused')
    expect(buyDateText({ symbol: 'ALPHA', state: 'set', date: '2026-11-17' }, true)).toContain('17 Nov')
  })
})

describe('Trade Activity screen', () => {
  it('renders the import box and a loading state before data arrives', () => {
    const html = renderToString(
      <QueryClientProvider client={new QueryClient()}>
        <GrowwTradeActivity />
      </QueryClientProvider>,
    )
    expect(html).toContain('data-testid="groww-import"')
    expect(html).toContain('nothing is saved until you press Add')
  })
})
