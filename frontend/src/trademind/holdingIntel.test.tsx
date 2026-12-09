// #390 S6-B: Portfolio / Groww Tracker intelligence line and the Reports finished-results card.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiError, api } from '../api/client'
import type { IntelRecord, StockIntelligenceCollection, StockIntelligenceRow } from '../api/stockIntelligence'
import HoldingIntelLine, { fetchHeldIntel, fetchHeldIntelRefs, type HeldIntel } from './HoldingIntelLine'
import ResearchOutcomes from './ResearchOutcomes'
import { collectionPath } from '../api/stockIntelligence'
import { heldSecurityId } from './portfolioRules'
import { isNotAvailable } from './intelLabels'

const rec = (h: 5 | 10 | 15, over: Partial<IntelRecord> = {}): IntelRecord => ({
  source: 'horizon_record', provenance: { table: 'horizon_records', id: h }, session_date: '2026-12-04', horizon_days: h,
  decision: 'TRADE', decision_hidden: false, reason: null, score: 70, model: { id: 1, name: `m${h}`, version: '1' },
  policy_code: null, plan: null, revision: 1, research_only: h !== 5, scan_key: null, input_cutoff: null, due_session: null,
  evidence_status: h === 5 ? 'available' : 'unvalidated', evidence_reason: null, actionable: h === 5, label: '',
  ...over,
})

const row = (symbol: string, id: number, over: Record<string, unknown> = {}): StockIntelligenceRow => ({
  identity: { security_id: id, symbol, name: symbol, status: 'active' },
  context: { state: 'fresh', latest_bar_date: '2026-12-04', latest_close: 100, latest_closed_session: '2026-12-04', source: 'candles' },
  horizons: {
    '5': { horizon_days: 5, research_only: false, status: 'recorded', latest: rec(5), scores: [] },
    '10': { horizon_days: 10, research_only: true, status: 'recorded', latest: rec(10), scores: [] },
    '15': { horizon_days: 15, research_only: true, status: 'no_record', latest: null, scores: [] },
  },
  ...over,
})

const coll = (stocks: StockIntelligenceRow[], next: number | null = null): StockIntelligenceCollection => ({
  as_of: '2026-12-04', filters: { horizons: [], session: null, state: null }, total: stocks.length, limit: 200, offset: 0,
  next_offset: next, universe_capped: false, unresolved_symbols: [], stocks, limitations: [], audience: 'owner',
})

const intel = (rows: StockIntelligenceRow[]): HeldIntel => ({
  ready: true, bySymbol: new Map(rows.map((r) => [r.identity.symbol!.toUpperCase(), r])),
})
const html = (el: React.ReactElement) => renderToString(el).replace(/<!-- -->/g, '')

afterEach(() => vi.restoreAllMocks())

describe('HoldingIntelLine', () => {
  it('shows 5, 10 and 15 day lines separately and never calls unvalidated research a recommendation', () => {
    const out = html(<HoldingIntelLine symbol="KEI" intel={intel([row('KEI', 7)])} />)
    expect(out).toContain('5-day:')
    expect(out).toContain('10-day:')
    expect(out).toContain('15-day:</b> No record yet')
    expect(out).toContain('Recommendation')
    expect(out).toContain('Research only, not advice')
    expect(out).toContain('Tested, not proven')
    // the 10-day research record shows no decision word
    const ten = out.split('intel-KEI-10')[1]!.split('</div>')[0]!
    expect(ten).not.toContain('TRADE')
    expect(ten).not.toContain('Recommendation')
  })

  it('says "not linked yet" for a stock the read does not know, and nothing while unavailable', () => {
    expect(html(<HoldingIntelLine symbol="ZZZ" intel={intel([row('KEI', 7)])} />)).toContain('Not linked to the stock record yet')
    expect(html(<HoldingIntelLine symbol="KEI" intel={{ ready: false, bySymbol: new Map() }} />)).toBe('')
  })
})

describe('fetchHeldIntel', () => {
  it('asks the read for exactly the wanted symbols in one call', async () => {
    const spy = vi.spyOn(api, 'stockIntelligenceList').mockResolvedValue(coll([row('KEI', 1), row('CYIENT', 2)], 200))
    const found = await fetchHeldIntel(['CYIENT', 'KEI'])
    expect(spy).toHaveBeenCalledTimes(1)
    expect(spy.mock.calls[0]?.[0]).toMatchObject({ symbol: ['CYIENT', 'KEI'] })
    expect([...found.keys()].sort()).toEqual(['CYIENT', 'KEI'])
  })

  it('an unknown symbol costs no extra call and is simply not found', async () => {
    const spy = vi.spyOn(api, 'stockIntelligenceList').mockResolvedValue(coll([row('KEI', 1)], 200))
    const found = await fetchHeldIntel(['KEI', 'NOPE'])
    expect(spy).toHaveBeenCalledTimes(1)
    expect(found.has('NOPE')).toBe(false)
  })

  it('splits more than 200 symbols into requests of 200', async () => {
    const spy = vi.spyOn(api, 'stockIntelligenceList').mockResolvedValue(coll([], 0))
    await fetchHeldIntel(Array.from({ length: 450 }, (_, i) => `S${i}`))
    expect(spy).toHaveBeenCalledTimes(3)
  })

  it('a 403 rejects as "not available", so the old view stays', async () => {
    vi.spyOn(api, 'stockIntelligenceList').mockRejectedValue(new ApiError('no', 403))
    await expect(fetchHeldIntel(['KEI'])).rejects.toSatisfy(isNotAvailable)
  })
})

describe('ResearchOutcomes', () => {
  const done = (h: 5 | 10 | 15, exit: string, ret: number): IntelRecord =>
    rec(h, { lifecycle: { state: 'completed', due_session: null, sessions_elapsed: h, exit_reason: exit, gross_return: ret } })
  const finished = row('KEI', 7, {
    horizons: {
      '5': { horizon_days: 5, research_only: false, status: 'recorded', latest: done(5, 'target', 0.052), scores: [] },
      '10': { horizon_days: 10, research_only: true, status: 'recorded', latest: rec(10), scores: [] },
      '15': { horizon_days: 15, research_only: true, status: 'recorded', latest: done(15, 'stop', -0.041), scores: [] },
    },
  })
  const draw = (sealed: boolean) => {
    const qc = new QueryClient()
    qc.setQueryData(['stock-intel-finished'], coll([finished]))
    return html(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <ResearchOutcomes sealed={sealed} />
        </MemoryRouter>
      </QueryClientProvider>,
    )
  }

  it('lists finished results per horizon without mixing them', () => {
    const out = draw(false)
    const s5 = out.split('research-outcomes-5')[1]!.split('research-outcomes-10')[0]!
    const s10 = out.split('research-outcomes-10')[1]!.split('research-outcomes-15')[0]!
    const s15 = out.split('research-outcomes-15')[1]!
    expect(s5).toContain('Reached the target')
    expect(s5).not.toContain('Hit the stop')
    expect(s10).toContain('Nothing has finished yet')
    expect(s15).toContain('Hit the stop')
    expect(s15).toContain('Research only, not advice')
    expect(out).toContain('Research, not advice')
  })

  it('hides return figures while the blind trial is sealed', () => {
    expect(draw(false)).toContain('5.2%')
    expect(draw(true)).not.toContain('5.2%')
  })
})


// INT-02: a holding that knows its permanent id is matched by that id, never by its symbol.
describe('matching a holding by security_id', () => {
  const byId = (rows: StockIntelligenceRow[]): HeldIntel => ({
    ready: true,
    bySymbol: new Map(rows.map((r) => [r.identity.symbol!.toUpperCase(), r])),
    byId: new Map(rows.map((r) => [r.identity.security_id!, r])),
  })

  it('a renamed stock shows its own line: the held symbol is the old one, the collection row carries the new one', () => {
    const intelNow = byId([row('NEWSYM', 7)])
    expect(html(<HoldingIntelLine symbol="OLDSYM" securityId={7} intel={intelNow} />)).toContain('5-day:')
    // matched by symbol alone (the old behaviour) it would have said nothing is linked
    expect(html(<HoldingIntelLine symbol="OLDSYM" intel={intelNow} />)).toContain('Not linked to the stock record yet')
  })

  it("a symbol that now belongs to ANOTHER stock never borrows that stock's line", () => {
    const intelNow = byId([row('OLDSYM', 99)]) // the symbol was reused by security 99
    const out = html(<HoldingIntelLine symbol="OLDSYM" securityId={7} intel={intelNow} />)
    expect(out).toContain('Not linked to the stock record yet')
    expect(out).not.toContain('5-day:')
  })

  it('without an id the symbol still matches, as before', () => {
    expect(html(<HoldingIntelLine symbol="kei" intel={byId([row('KEI', 3)])} />)).toContain('5-day:')
  })

  it('asks for holdings that know their id by id, the rest by symbol, in one call', async () => {
    const spy = vi.spyOn(api, 'stockIntelligenceList').mockResolvedValue(coll([row('NEWSYM', 7), row('KEI', 3)]))
    const found = await fetchHeldIntelRefs([
      { symbol: 'OLDSYM', securityId: 7 },
      { symbol: 'kei' },
      { symbol: 'KEI' },
    ])
    expect(spy).toHaveBeenCalledTimes(1)
    expect(spy.mock.calls[0]?.[0]).toMatchObject({ securityId: [7], symbol: ['KEI'] })
    expect(found.byId.get(7)?.identity.symbol).toBe('NEWSYM')
    expect(found.bySymbol.get('KEI')?.identity.security_id).toBe(3)
  })

  it('puts the ids on the wire as security_id', () => {
    expect(collectionPath({ securityId: [7, 9], limit: 200 })).toBe('/ml/stock-intelligence?limit=200&security_id=7&security_id=9')
  })

  it("a held row takes the position's id first, else the brain decision's", () => {
    expect(heldSecurityId({ position: { security_id: 5 } as never, decision: { security_id: 6 } as never })).toBe(5)
    expect(heldSecurityId({ position: null, decision: { security_id: 6 } as never })).toBe(6)
    expect(heldSecurityId({ position: { security_id: null } as never, decision: null })).toBeNull()
  })
})
