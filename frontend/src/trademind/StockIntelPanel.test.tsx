import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiError, api } from '../api/client'
import type {
  IntelHorizon,
  IntelRecord,
  StockIntelligenceCollection,
  StockIntelligenceDetail,
} from '../api/stockIntelligence'
import {
  IntelCollectionView,
  IntelDetailView,
  StockIntelCollectionPanel,
  StockIntelPanel,
  fetchIntelCollection,
  fetchIntelDetail,
} from './StockIntelPanel'

const model = { id: 1, name: 'm', version: 'v1' } as never

function rec(h: IntelHorizon, over: Partial<IntelRecord> = {}): IntelRecord {
  return {
    source: 'horizon_record',
    provenance: { table: 'horizon_records', id: h },
    session_date: '2026-12-04',
    horizon_days: h,
    decision: 'TRADE',
    decision_hidden: false,
    reason: null,
    score: 0.5 + h / 100,
    model,
    policy_code: null,
    plan: null,
    revision: 1,
    research_only: h !== 5,
    scan_key: null,
    input_cutoff: null,
    due_session: null,
    evidence_status: h === 5 ? 'available' : 'unvalidated',
    evidence_reason: null,
    actionable: h === 5,
    label: h === 5 ? `Recommended ${h}D` : `Research ${h}D idea`,
    lifecycle: { state: 'in_progress', due_session: null, sessions_elapsed: 1 },
    ...over,
  } as IntelRecord
}

function hd(h: IntelHorizon, latest: IntelRecord | null) {
  return {
    horizon_days: h,
    research_only: h !== 5,
    status: latest ? ('recorded' as const) : ('no_record' as const),
    latest,
    latest_is_latest_session: true,
    record_history: [],
    score_history: [],
    outcomes: { research_records: [] },
    truncated: false,
    ...(latest ? {} : { note: `Nothing recorded for ${h}-day.` }),
  }
}

const identity = { security_id: 7, symbol: 'TCS', name: 'TCS', status: 'active' }
const context = { state: 'fresh', latest_bar_date: '2026-12-04', latest_close: 1, latest_closed_session: '2026-12-04', source: 'candles' }

const detail: StockIntelligenceDetail = {
  identity,
  context,
  window: { since: '2026-11-01', until: '2026-12-04', max_sessions: 30, limit_per_list: 30 },
  horizons: { '5': hd(5, rec(5)), '10': hd(10, rec(10)), '15': hd(15, null) },
  limitations: ['Validation status is computed on read.'],
  audience: 'owner',
}

const collection: StockIntelligenceCollection = {
  as_of: '2026-12-04',
  filters: { horizons: [5, 10, 15], session: null, state: null },
  total: 1,
  limit: 100,
  offset: 0,
  next_offset: null,
  universe_capped: false,
  unresolved_symbols: [],
  stocks: [
    {
      identity,
      context,
      horizons: {
        '5': { horizon_days: 5, research_only: false, status: 'recorded', latest: rec(5), scores: [] },
        '10': { horizon_days: 10, research_only: true, status: 'recorded', latest: rec(10), scores: [] },
        '15': { horizon_days: 15, research_only: true, status: 'no_record', latest: null, scores: [] },
      },
    },
  ],
  limitations: ['Only the latest answer per horizon.'],
  audience: 'owner',
}

const clean = (s: string) => s.replace(/<!-- -->/g, '')
afterEach(() => vi.restoreAllMocks())

describe('stock details panel', () => {
  it('shows three separate horizon sections, each with its own badge', () => {
    const html = clean(renderToString(<IntelDetailView detail={detail} />))
    expect(html).toContain('data-testid="intel-h5"')
    expect(html).toContain('data-testid="intel-h10"')
    expect(html).toContain('data-testid="intel-h15"')
    expect(html).toContain('Recommended 5D')
    expect(html).toContain('Recommendation')
    expect(html).toContain('Research 10D idea')
    expect(html).toContain('Research only, not advice')
    expect(html).toContain('About this data')
  })

  it("the Brain line ends the server's sentence once, with no double full stop (#390 browser check)", () => {
    const brain = {
      source: 'brain_horizon_decision', provenance: { table: 'brain_horizon_decisions', id: 1 }, session_date: '2026-12-04',
      horizon_days: 5, state: 'decided', word: 'WATCH', score: 0.78, model, evidence_status: 'unvalidated', outcome: null,
      actionable: false, label: "The Brain's assessment for this horizon: owner view, not a recommendation.",
    }
    const d = { ...detail, horizons: { ...detail.horizons, '5': { ...hd(5, rec(5)), brain_latest: brain } } } as never
    const line = clean(renderToString(<IntelDetailView detail={d} />)).match(/data-testid="intel-brain"[^>]*>([^<]*)</)![1]!
    expect(line).toContain('not a recommendation. Experiment, not advice')
    expect(line).not.toContain('..')
  })

  it('a no_record horizon shows its own note and never borrows another horizon', () => {
    const html = clean(renderToString(<IntelDetailView detail={detail} />))
    expect(html).toContain('Nothing recorded for 15-day.')
    expect(html.split('Research 15D').length).toBe(1)
  })

  it('unvalidated research is never shown as a recommendation', () => {
    const d = { ...detail, horizons: { '10': hd(10, rec(10)) } }
    const html = clean(renderToString(<IntelDetailView detail={d} />))
    expect(html).not.toContain('>Recommendation<')
    expect(html).toContain('Tested, not proven')
  })

  it('a member sees only the 5-day section', () => {
    const d = { ...detail, audience: 'member' as const, horizons: { '5': detail.horizons['5'] } }
    const html = renderToString(<IntelDetailView detail={d} />)
    expect(html).toContain('intel-h5')
    expect(html).not.toContain('intel-h10')
  })

  it('403 keeps the old view: detail fetch says unavailable and the panel renders nothing', async () => {
    vi.spyOn(api, 'stockIntelligenceResolve').mockRejectedValue(new ApiError('no', 403))
    expect(await fetchIntelDetail('TCS')).toEqual({ state: 'unavailable' })
    const qc = new QueryClient()
    qc.setQueryData(['stockIntelDetail', 'TCS'], { state: 'unavailable' })
    const html = renderToString(
      <QueryClientProvider client={qc}>
        <StockIntelPanel symbol="TCS" />
      </QueryClientProvider>,
    )
    expect(html).toBe('')
  })

  it('a member page that already holds the stock id skips the resolve route (members get 403 on it)', async () => {
    const resolve = vi.spyOn(api, 'stockIntelligenceResolve').mockRejectedValue(new ApiError('no', 403))
    const read = vi.spyOn(api, 'stockIntelligence').mockResolvedValue({ ...detail, audience: 'member' as const })
    const res = await fetchIntelDetail('TCS', 4242)
    expect(resolve).not.toHaveBeenCalled()
    expect(read).toHaveBeenCalledWith(4242, { days: 30, limit: 120 })
    expect(res).toEqual({ state: 'ok', data: expect.objectContaining({ audience: 'member' }) })
    // no id known (the old path): the resolve call is still made
    await fetchIntelDetail('TCS')
    expect(resolve).toHaveBeenCalledTimes(1)
  })

  it('renders the panel from the shared read when available', () => {
    const qc = new QueryClient()
    qc.setQueryData(['stockIntelDetail', 'TCS'], { state: 'ok', data: detail })
    const html = renderToString(
      <QueryClientProvider client={qc}>
        <StockIntelPanel symbol="TCS" />
      </QueryClientProvider>,
    )
    expect(html).toContain('stock-intel-panel')
  })
})

describe('daily scan and discover collection', () => {
  it('makes exactly one collection request', async () => {
    const list = vi.spyOn(api, 'stockIntelligenceList').mockResolvedValue(collection)
    const detailSpy = vi.spyOn(api, 'stockIntelligence')
    const res = await fetchIntelCollection()
    expect(res.state).toBe('ok')
    expect(list).toHaveBeenCalledTimes(1)
    expect(detailSpy).not.toHaveBeenCalled()
  })

  it('403 is unavailable, not an error, and the panel renders nothing', async () => {
    vi.spyOn(api, 'stockIntelligenceList').mockRejectedValue(new ApiError('no', 403))
    expect(await fetchIntelCollection()).toEqual({ state: 'unavailable' })
    const qc = new QueryClient()
    qc.setQueryData(['stockIntelCollection'], { state: 'unavailable' })
    expect(
      renderToString(
        <QueryClientProvider client={qc}>
          <StockIntelCollectionPanel title="x" />
        </QueryClientProvider>,
      ),
    ).toBe('')
  })

  it('other errors are still raised', async () => {
    vi.spyOn(api, 'stockIntelligenceList').mockRejectedValue(new ApiError('boom', 500))
    await expect(fetchIntelCollection()).rejects.toThrow('boom')
  })

  it('shows each horizon separately, research as not advice, and a no-record note', () => {
    const html = clean(renderToString(<IntelCollectionView data={collection} />))
    expect(html).toContain('data-testid="cell-TCS-5"')
    expect(html).toContain('Recommended 5D')
    expect(html).toContain('Research 10D idea · score 60 · Research only, not advice')
    expect(html).toContain('No 15-day answer')
  })

  it('limits rows to the listed stocks', () => {
    const html = renderToString(<IntelCollectionView data={collection} onlySymbols={['INFY']} />)
    expect(html).toContain('No stocks have a saved reading')
    expect(html).not.toContain('cell-TCS')
  })

  it('a member sees only the 5-day column', () => {
    const html = renderToString(<IntelCollectionView data={{ ...collection, audience: 'member' }} />)
    expect(html).toContain('5-day')
    expect(html).not.toContain('10-day')
  })
})
