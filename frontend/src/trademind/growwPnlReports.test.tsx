// #715: the Groww P&L report screen and its numbers. All data is invented.
import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import type { GrowwPnl, GrowwPnlTrade } from '../api/types'
import { PnlView } from './GrowwPnlReports'
import { filterTrades, groupBy, periodRange, summarise, toCsv, type PnlFilter } from './growwPnlRules'

const t = (name: string, sell_date: string, pnl: number, remark: string | null = null): GrowwPnlTrade => ({
  isin: `INE${name}`,
  name,
  quantity: 10,
  buy_date: '2025-05-01',
  buy_price: 100,
  buy_value: 1000,
  sell_date,
  sell_price: 100 + pnl / 10,
  sell_value: 1000 + pnl,
  pnl,
  remark,
})
const TRADES = [t('ALPHA', '2026-12-03', 200), t('BETA', '2026-10-10', -100, 'Intraday trade'), t('GAMMA', '2025-06-15', 50)]
const FILE: GrowwPnl['file'] = {
  period_start: '2025-01-01',
  period_end: '2026-12-04',
  uploaded_at: '2026-12-05T07:00:00Z',
  trades_count: 3,
  realised: 150,
  unrealised: 0,
  charges: { STT: 30 },
  charges_total: 30,
}
const F: PnlFilter = { period: 'all', from: '', to: '', stock: '', result: 'all', kind: 'all' }
const names = (f: Partial<PnlFilter>) => filterTrades(TRADES, { ...F, ...f }, '2026-12-05').map((x) => x.name)

describe('Groww P&L report (#715)', () => {
  it('each period holds the sales of that period', () => {
    expect(names({ period: 'week' })).toEqual(['ALPHA'])
    expect(names({ period: 'quarter' })).toEqual(['ALPHA', 'BETA'])
    expect(names({ period: 'lastfy' })).toEqual(['GAMMA'])
    expect(periodRange('fy', '2026-02-10')).toEqual(['2025-04-01', '2026-02-10'])
    expect(periodRange('lastfy', '2026-12-05')).toEqual(['2025-04-01', '2026-03-31'])
  })

  it('filters by stock, profit or loss, and type', () => {
    expect(names({ stock: 'bet' })).toEqual(['BETA'])
    expect(names({ result: 'profit' })).toEqual(['ALPHA', 'GAMMA'])
    expect(names({ kind: 'intraday' })).toEqual(['BETA'])
  })

  it('charges are Groww’s total for the whole file, and an estimated share for part of it', () => {
    const whole = summarise(TRADES, TRADES, FILE)
    expect([whole.profit, whole.charges, whole.net, whole.chargesExact]).toEqual([150, 30, 120, true])
    const part = summarise(TRADES.slice(0, 1), TRADES, FILE)
    expect(part.chargesExact).toBe(false)
    expect(part.charges).toBeCloseTo((30 * 2200) / 6150, 5)
  })

  it('groups by stock (best first) and by month (newest first)', () => {
    expect(groupBy(TRADES, 'stock').map((g) => g.label)).toEqual(['ALPHA', 'GAMMA', 'BETA'])
    expect(groupBy(TRADES, 'month').map((g) => g.key)).toEqual(['2026-12', '2026-10', '2025-06'])
  })

  it('the downloaded file keeps a formula-like name as text', () => {
    expect(toCsv([t('=cmd', '2026-12-03', 1)])).toContain("\n'=cmd,")
  })

  it('shows the cards, filters and trade rows', () => {
    const html = renderToString(<PnlView data={{ file: FILE, trades: TRADES }} today="2026-12-05" />)
    for (const text of ['Profit before charges', 'Charges (from Groww)', 'By stock', 'Search a stock', 'ALPHA']) {
      expect(html).toContain(text)
    }
  })
})
