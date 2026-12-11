import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import type { IntelCorporateActions, IntelFlows } from '../api/stockIntelligence'
import { CorporateActionsBlock, FlowsBlock } from './StockProfileFlows'

const clean = (h: string) => h.replace(/<!-- -->/g, '')
const ca = (over: Partial<IntelCorporateActions> = {}): IntelCorporateActions => ({
  as_of: '2026-12-09', status: 'listed', dividend_note: 'Dividends are listed only where one was entered by hand.',
  items: [{ kind: 'split', ex_date: '2026-11-20', when: 'recent', ratio_label: '1:5', detail: null, source: 'upcoming_events', verified: null }],
  price_history_flags: [{ kind: 'split', ex_date: '2026-11-20', text: 't', note: 'The stored prices still carry the drop.' }],
  price_history_status: 'not_adjusted', ...over,
})
const flows = (over: Partial<IntelFlows> = {}): IntelFlows => ({
  as_of: '2026-12-09',
  delivery: { status: 'available', latest: { date: '2026-12-09', delivery_pct: 61.4 }, average_pct: 55.2, sessions: [] },
  deals: { status: 'available', feed_status: 'available', window_days: 14, count: 2, net_quantity: 100, deals: [{ date: '2026-12-05', kind: 'bulk', client: 'FICTO FUND', side: 'BUY', quantity: 50000, price: 100 }] },
  institutional: { status: 'available', days: [{ date: '2026-12-09', fii_net_cr: -1200, dii_net_cr: 900 }] },
  ...over,
})

describe('profile corporate actions', () => {
  it('lists the action and shows the not-adjusted flag and the dividend note', () => {
    const h = clean(renderToString(<CorporateActionsBlock ca={ca()} />))
    expect(h).toContain('Stock split (1:5)')
    expect(h).toContain('Price history not adjusted for a split on 20 Nov')
    expect(h).toContain('Dividends are listed only where')
  })
  it('none known, unknown flag and missing block are explicit', () => {
    expect(clean(renderToString(<CorporateActionsBlock ca={ca({ status: 'none_known', items: [], price_history_flags: [], price_history_status: 'unknown' })} />))).toContain('No recent or upcoming company actions')
    expect(renderToString(<CorporateActionsBlock ca={ca({ status: 'none_known', items: [], price_history_flags: [], price_history_status: 'unknown' })} />)).toContain('could not be checked')
    expect(renderToString(<CorporateActionsBlock ca={undefined} />)).toContain('not available')
  })
})

describe('profile flows', () => {
  it('shows delivery, deals and market-wide FII/DII clearly labelled', () => {
    const h = clean(renderToString(<FlowsBlock flows={flows()} />))
    expect(h).toContain('61% of shares')
    expect(h).toContain('Big deals: 2 in the last 14 days')
    expect(h).toContain('Market-wide, not this stock')
    expect(h).toContain('foreign investors sold ₹1,200 crore net')
  })
  it('missing feeds say so and never show zero', () => {
    const h = clean(renderToString(<FlowsBlock flows={flows({ delivery: { status: 'missing' }, institutional: { status: 'missing', days: [] }, deals: { status: 'none_in_window', feed_status: 'missing' } })} />))
    expect(h).toContain('Delivery: not available')
    expect(h).toContain('Market-wide investors: not available')
    expect(h).toContain('no data yet')
    expect(renderToString(<FlowsBlock flows={undefined} />)).toContain('not available')
  })
  it('stale data is marked', () => {
    expect(renderToString(<FlowsBlock flows={flows({ institutional: { status: 'stale', days: [{ date: '2026-11-20', fii_net_cr: 5, dii_net_cr: null }] } })} />)).toContain('feed is behind')
  })
})
