// #390 (xfail D): on the day a stock is renamed the lists name it by TODAY's symbol (`current_symbol`), as the Stock
// page does; an older server without the field keeps showing the row's own symbol.
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import type { StockIntelligenceCollection, StockIntelligenceRow } from '../api/stockIntelligence'
import { IntelCollectionView, rowSymbol } from './StockIntelPanel'

const row = (identity: Record<string, unknown>): StockIntelligenceRow =>
  ({
    identity: { security_id: 7, symbol: 'OLDSYM', name: 'A renamed company', status: 'active', ...identity },
    context: { state: 'fresh', latest_bar_date: '2026-12-04', latest_close: 100, latest_closed_session: '2026-12-04', source: 'candles' },
    horizons: { '5': { horizon_days: 5, research_only: false, status: 'no_record', latest: null, scores: [] } },
  }) as unknown as StockIntelligenceRow

const coll = (stocks: StockIntelligenceRow[]): StockIntelligenceCollection => ({
  as_of: '2026-12-04', filters: { horizons: [], session: null, state: null }, total: stocks.length, limit: 200, offset: 0,
  next_offset: null, universe_capped: false, unresolved_symbols: [], stocks, limitations: [], audience: 'owner',
})

const draw = (data: StockIntelligenceCollection, onlySymbols?: string[]) =>
  renderToString(
    <MemoryRouter>
      <IntelCollectionView data={data} onlySymbols={onlySymbols} />
    </MemoryRouter>,
  ).replace(/<!-- -->/g, '')

describe('Discover names a renamed stock by today\'s symbol', () => {
  it('shows current_symbol, not the symbol of the last closed session', () => {
    expect(rowSymbol({ symbol: 'OLDSYM', current_symbol: 'NEWSYM' })).toBe('NEWSYM')
    const out = draw(coll([row({ current_symbol: 'NEWSYM' })]))
    expect(out).toContain('<td>NEWSYM</td>')
    expect(out).toContain('data-testid="cell-NEWSYM-5"')
    expect(out).not.toContain('OLDSYM')
  })
  it('an older server without current_symbol keeps the row\'s own symbol', () => {
    expect(rowSymbol({ symbol: 'OLDSYM' })).toBe('OLDSYM')
    expect(rowSymbol({ symbol: 'OLDSYM', current_symbol: null })).toBe('OLDSYM')
    expect(draw(coll([row({})]))).toContain('<td>OLDSYM</td>')
  })
  it('a screen that lists its own stocks finds the row by either symbol', () => {
    const data = coll([row({ current_symbol: 'NEWSYM' })])
    expect(draw(data, ['NEWSYM'])).toContain('<td>NEWSYM</td>')
    expect(draw(data, ['OLDSYM'])).toContain('<td>NEWSYM</td>')
    expect(draw(data, ['OTHER'])).not.toContain('<td>NEWSYM</td>')
  })
})
