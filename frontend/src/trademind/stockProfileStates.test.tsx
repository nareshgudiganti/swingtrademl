import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import type { IntelProfileStates, StockIntelligenceDetail } from '../api/stockIntelligence'
import { IntelDetailView } from './StockIntelPanel'
import { StockProfileStates, stateLines } from './StockProfileStates'

const st = (over: Partial<IntelProfileStates> = {}): IntelProfileStates => ({ resolved: 'yes', coverage: 'covered', score: 'available', freshness: 'fresh', ...over })
const text = (s: IntelProfileStates, bar: string | null = '2026-12-04', score: number | null = 0.62) => stateLines(s, bar, score).map((l) => l.text).join(' | ')
const detail = (audience: 'owner' | 'member', states: IntelProfileStates | undefined, over: Record<string, unknown> = {}) =>
  ({
    audience, identity: { security_id: 4242, symbol: 'FICTO', name: 'FICTO', status: 'active' },
    context: { state: 'fresh', latest_bar_date: '2026-12-04', latest_close: 1, latest_closed_session: '2026-12-04', source: 'candles' },
    window: { since: '', until: '', max_sessions: 30, limit_per_list: 30 }, horizons: { '5': { horizon_days: 5, research_only: false, status: 'no_record', latest: null, latest_is_latest_session: true, record_history: [], score_history: [], outcomes: { research_records: [] }, truncated: false } },
    limitations: [], states, ...over,
  }) as unknown as StockIntelligenceDetail
const clean = (h: string) => h.replace(/<!-- -->/g, '')

describe('D24 profile states', () => {
  it('covered + score on file + fresh', () => {
    const t = text(st())
    expect(t).toContain('This stock is covered.')
    expect(t).toContain('A 5-day score is on file: 62 out of 100 (a ranking number, not a chance of profit).')
    expect(t).toContain('Prices are up to date (latest: 4 Dec).')
  })
  it('not covered uses the #876 wording', () => expect(text(st({ coverage: 'not_covered' }))).toContain('This stock is not covered.'))
  it('unknown coverage shows nothing about coverage', () => expect(text(st({ coverage: 'unknown' }))).not.toMatch(/covered/))
  it('score unavailable says Not available and never 0', () => {
    const t = text(st({ score: 'unavailable' }), '2026-12-04', null)
    expect(t).toContain('No 5-day score is on file for this stock. Not available.')
    expect(t).not.toMatch(/\b0 out of 100/)
  })
  it('stale names the latest price date', () => expect(text(st({ freshness: 'stale' }), '2026-12-02')).toContain('Prices are out of date: the latest on file is 2 Dec.'))
  it('no prices on file', () => expect(text(st({ freshness: 'no_prices' }), null)).toContain('No prices are on file for this stock.'))
  it('an older server without states shows nothing', () => expect(renderToString(<StockProfileStates detail={detail('member', undefined)} />)).toBe(''))
  it('the owner sees the states', () => {
    const h = clean(renderToString(<IntelDetailView detail={detail('owner', st({ score: 'unavailable', freshness: 'stale' }))} />))
    expect(h).toContain('data-testid="profile-states"')
    expect(h).toContain('Prices are out of date: the latest on file is 4 Dec.')
  })
  it('a member sees the states even with no data_checks', () => {
    const h = clean(renderToString(<IntelDetailView detail={detail('member', st({ coverage: 'not_covered' }), { data_checks: null })} />))
    expect(h).toContain('This stock is not covered.')
    expect(h).not.toContain('intel-data-checks')
  })
})
