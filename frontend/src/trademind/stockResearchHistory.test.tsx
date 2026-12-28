// V2-M06-T02: the owner's "Research history" tab on the stock's full-analysis page. Fictional data only.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { beforeAll, describe, expect, it, vi } from 'vitest'

import { ApiError, api } from '../api/client'
import type { BrainRun } from '../api/types'
import type { StockIntelligenceDetail } from '../api/stockIntelligence'
import type { EvidenceTimelineData, TimelineEvent } from './evidenceTimeline'
import { LOOK_KEY } from './look'
import { fetchIntelDetail, IntelDetailView, type IntelResult } from './StockIntelPanel'
import { ResearchHistoryView, type HistoryQuery } from './StockResearchHistory'
import { ACTIONABLE } from './recommendationFixtures'
import TradeMindApp from './TradeMindApp'

const store = new Map<string, string>()
beforeAll(() => {
  vi.stubGlobal('localStorage', {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => void store.set(k, v),
    removeItem: (k: string) => void store.delete(k),
    clear: () => store.clear(),
  })
  vi.stubGlobal('window', {
    localStorage: globalThis.localStorage,
    location: { search: '' },
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => true,
  })
})

const text = (html: string) => html.replace(/<!-- -->/g, '').replace(/&#x27;/g, "'")

const event = (session_date: string, kind = 'score'): TimelineEvent => ({
  session_date, kind, known_at: null, horizon_days: 5, source: 'score_ledger',
  trace: { table: 'score_ledger', id: 1 }, text: `Demo ${kind} on ${session_date}`,
})

const timelineData = (events: TimelineEvent[], over: Partial<EvidenceTimelineData> = {}): EvidenceTimelineData => ({
  security_id: 4242, symbol: 'DEMO', basis: "today's view", book: 'paper', audience: 'owner',
  window: { since: '2026-09-17', until: '2026-10-16' }, truncated: false, events, ...over,
})

const horizon = (h: number, status: 'recorded' | 'no_record', latestSession = true) => ({
  horizon_days: h, research_only: h !== 5, status, latest_is_latest_session: latestSession,
  latest: status === 'recorded' ? { session_date: '2026-10-09', score: 0.6 } : null,
  record_history: [], score_history: [], outcomes: { research_records: [] }, truncated: false,
})

const detailData = (over: Record<string, unknown> = {}): IntelResult<StockIntelligenceDetail> => ({
  state: 'ok',
  data: {
    states: { resolved: 'yes', coverage: 'covered', score: 'available', freshness: 'fresh' },
    identity: { security_id: 4242, symbol: 'DEMO', name: 'Demo', status: 'active' },
    context: { state: 'fresh', latest_bar_date: '2026-10-16', latest_close: 100, latest_closed_session: '2026-10-16', source: 'stored' },
    window: { since: '2026-09-17', until: '2026-10-16', max_sessions: 30, limit_per_list: 30 },
    horizons: { '5': horizon(5, 'recorded'), '10': horizon(10, 'no_record'), '15': horizon(15, 'recorded', false) },
    limitations: ['Demo limitation from the server.'],
    audience: 'owner',
    data_checks: null,
    ...over,
  } as unknown as StockIntelligenceDetail,
})

const ok = <T,>(data: T): HistoryQuery<T> => ({ data, isError: false, isPending: false })
const loading: HistoryQuery<never> = { isError: false, isPending: true, fetchStatus: 'fetching' }
const failed = (status: number): HistoryQuery<never> => ({ isError: true, isPending: false, error: new ApiError('x', status) })

const view = (timeline: HistoryQuery<EvidenceTimelineData>, detail: HistoryQuery<IntelResult<StockIntelligenceDetail> | null> = ok(detailData()), resolve: HistoryQuery<unknown> = ok({})) =>
  text(renderToString(
    <MemoryRouter>
      <ResearchHistoryView symbol="DEMO" resolve={resolve} timeline={timeline} detail={detail} />
    </MemoryRouter>,
  ))

describe('the research history answer', () => {
  it('says first from when to when records are on file, then the records, checks and limits', () => {
    const html = view(ok(timelineData([event('2026-09-18'), event('2026-10-16'), event('2026-10-16', 'renamed')])))
    expect(html).toContain('Saved research for DEMO in this period runs from 18 Sept 2026 to 16 Oct 2026.')
    expect(html).toContain('17 Sept 2026 to 16 Oct 2026')
    expect(html).toContain('not proof that a model works, and not advice')
    expect(html).toContain('No 10-day research record is on file.')
    expect(html).toContain('The latest 15-day research record is from 09 Oct 2026, older than the latest trading day.')
    expect(html).toContain('10-day and 15-day lines are research only')
    expect(html).toContain('Demo limitation from the server.')
    expect(html).toContain('data-testid="intel-data-checks"')
    expect(html).toContain('href="/trademind/research-journal"')
    expect(html).not.toContain('pick a time.')
    expect(html.indexOf('history-answer')).toBeLessThan(html.indexOf('evt-body'))
  })

  it('one day of records says one day', () => {
    expect(view(ok(timelineData([event('2026-10-16')])))).toContain('Saved research for DEMO in this period is all from 16 Oct 2026.')
  })

  it('an empty period is about the period only, and a cut list says so', () => {
    const none = view(ok(timelineData([])))
    expect(none).toContain('No saved research was found for DEMO between 17 Sept 2026 and 16 Oct 2026.')
    expect(none).toContain('Older records are not shown here')
    expect(view(ok(timelineData([event('2026-10-16')], { truncated: true })))).toContain('some older entries in this period are not shown')
  })

  it('out-of-date prices are named', () => {
    const html = view(ok(timelineData([])), ok(detailData({ context: { state: 'stale', latest_bar_date: '2026-10-01' } })))
    expect(html).toContain('Prices are out of date: the latest on file is 01 Oct 2026.')
  })
})

describe('a saved score without a research record', () => {
  const gap = { code: 'unknown', text: 'Demo reason for no score.' }
  const saved = (session_date: string, score: number | null, id = 1) => ({
    source: 'score_ledger', ledger_source: 'v1_scan', provenance: { table: 'score_ledger', id }, session_date,
    horizon_days: 5, score, status: 'scored', revision: 1, actionable: false, label: 'A recorded score: not advice.',
  })
  const unscored = (score_history: unknown[], five: Record<string, unknown> = {}) => ok(detailData({
    states: { resolved: 'yes', coverage: 'covered', score: 'unavailable', freshness: 'fresh' },
    horizons: {
      '5': { ...horizon(5, 'no_record'), note: "No 5-day record exists for this stock. Another horizon's record is never used instead.", score_history, ...five },
    },
    data_checks: { session: '2026-10-16', score_gap: gap },
  }))
  const listed = ok(timelineData([event('2026-10-16')]))

  it('names the saved score, never says there is none, and gives no reason for a missing one', () => {
    const html = view(listed, unscored([saved('2026-10-16', 0.64, 2), saved('2026-10-15', 0.58)]))
    expect(html).toContain('A saved 5-day score is on file from 16 Oct 2026: 64 out of 100 (a ranking number, not a chance of profit).')
    expect(html).not.toContain('No 5-day score is on file')
    expect(html).not.toContain(gap.text)
  })

  it('says the research record is what is missing, apart from the score', () => {
    const html = view(listed, unscored([saved('2026-10-16', 0.64)]))
    expect(html).toContain('No 5-day research record is on file.')
    expect(html).not.toContain('No 5-day record exists')
  })

  it('a research record without a score does not hide a saved score', () => {
    const latest = { session_date: '2026-10-16', score: null }
    const html = view(listed, unscored([saved('2026-10-16', 0.64)], { status: 'recorded', latest, latest_is_latest_session: true }))
    expect(html).toContain('A saved 5-day score is on file from 16 Oct 2026')
    expect(html).not.toContain('No 5-day score is on file')
  })

  it('an entry without a number is passed over, and is not a score', () => {
    expect(view(listed, unscored([saved('2026-10-16', null, 2), saved('2026-10-15', 0.58)]))).toContain('from 15 Oct 2026: 58 out of 100')
    const none = view(listed, unscored([saved('2026-10-16', null)]))
    expect(none).toContain('No 5-day score is on file for this stock in the last 30 trading days.')
    expect(none).toContain(gap.text)
  })
})

// TM-102 (#1252): the dated list reads up to 120 saved entries, so the checks must look as far back as it does.
describe('an older saved score behind many entries without a number', () => {
  const entry = (id: number, session_date: string, score: number | null) => ({
    source: 'score_ledger', ledger_source: 'v1_scan', provenance: { table: 'score_ledger', id }, session_date,
    horizon_days: 5, score, status: 'scored', revision: 1, actionable: false, label: 'A recorded score: not advice.',
  })
  const entries = [...Array.from({ length: 35 }, (_, i) => entry(100 - i, '2026-10-16', null)), entry(1, '2026-09-21', 0.58)]
  /** The real read, against a server that keeps to the limit it is asked for. */
  const read = async (audience: 'owner' | 'member', all = entries) => {
    const spy = vi.spyOn(api, 'stockIntelligence').mockImplementation(async (_id, opts) => {
      const found = detailData({
        audience,
        states: { resolved: 'yes', coverage: 'covered', score: 'unavailable', freshness: 'fresh' },
        horizons: { '5': { ...horizon(5, 'recorded'), latest: { session_date: '2026-10-16', score: null, label: 'Demo', evidence_status: 'unvalidated', provenance: {}, model: {} }, score_history: all.slice(0, opts?.limit ?? 60), truncated: all.length > (opts?.limit ?? 60) } },
        corporate_actions: undefined,
      })
      return (found as { data: StockIntelligenceDetail }).data
    })
    const res = await fetchIntelDetail('DEMO', 4242)
    spy.mockRestore()
    return res as { state: 'ok'; data: StockIntelligenceDetail }
  }
  const box = (d: StockIntelligenceDetail) => text(renderToString(<IntelDetailView detail={d} />))

  it('the tab and the stock page box both name that score and its date', async () => {
    const res = await read('owner')
    for (const html of [view(ok(timelineData([event('2026-09-21')])), ok(res)), box(res.data)]) {
      expect(html).toContain('A saved 5-day score is on file from 21 Sept 2026: 58 out of 100')
      expect(html).not.toContain('No 5-day score is on file')
    }
  })

  it('a member is told nothing false and nothing new', async () => {
    const html = box((await read('member')).data)
    expect(html).toContain('This stock’s research record has no 5-day score.')
    for (const hidden of ['No 5-day score is on file', '58 out of 100', '21 Sept 2026']) expect(html).not.toContain(hidden)
  })

  it('the score chart in the box still draws the newest 30 entries only, and says so', async () => {
    const html = box((await read('owner', [...Array.from({ length: 30 }, (_, i) => entry(100 - i, '2026-10-16', 0.6)), entry(1, '2026-10-12', 0.58)])).data)
    expect(html.split('data-testid="score-day"').length - 1).toBe(1)
    expect(html).toContain('Only the most recent days are shown.')
  })

  it('with no score in the period, the sentence speaks for the period only', async () => {
    const res = await read('owner', entries.slice(0, 35))
    for (const html of [view(ok(timelineData([])), ok(res)), box(res.data)]) {
      expect(html).toContain('No 5-day score is on file for this stock in the last 30 trading days.')
    }
  })
})

describe('loading, failure and refusal', () => {
  it('loading claims nothing', () => {
    const html = view(loading, loading)
    expect(html).toContain('data-state="loading"')
    expect(html).not.toContain('No saved research')
  })

  it('a failed read offers no false "nothing on record"', () => {
    const html = view(failed(500), failed(500))
    expect(html).toContain('This does not mean nothing was saved.')
    expect(html).not.toContain('No saved research')
    expect(html).not.toContain('is on file')
  })

  it('a stock that cannot be found is said as not found by the app', () => {
    expect(view(loading, loading, failed(404))).toContain('could not find a stock under DEMO')
    expect(view(failed(404))).toContain('This does not mean nothing was saved.')
  })

  it('a refusal draws no history at all', () => {
    for (const html of [view(failed(403)), view(ok(timelineData([event('2026-10-16')])), ok({ state: 'unavailable' }))]) {
      expect(html).toContain('data-state="forbidden"')
      expect(html).not.toContain('Demo score')
    }
  })

  it('a failed refresh keeps what was loaded and says it is old', () => {
    const stale: HistoryQuery<EvidenceTimelineData> = {
      data: timelineData([event('2026-10-16')]), isError: true, isPending: false, error: new ApiError('x', 500), dataUpdatedAt: 1,
    }
    const html = view(stale)
    expect(html).toContain('data-testid="stale-notice"')
    expect(html).toContain('Demo score on 2026-10-16')
  })
})

const RUN = {
  run_id: 'r1', kind: 'nightly', as_of: '2026-10-16', live: true, ms: 1, error: null, counts: {}, status: 'done',
  started_at: '2026-10-16T13:20:00Z', banner: { mode: 'NORMAL', headline: 'Demo.' }, book: 'bot',
  modules: {}, quality: { overall: null, stale: [] }, sectors: [], situations: [], portfolio: {},
  decisions: [{
    id: 1, run_id: 'r1', symbol: 'DEMO', security_id: 4242, kind: 'idea', recommendation: ACTIONABLE, word: 'WAIT', reasons: ['demo'],
    entry_low: 100, entry_high: 102, target: 108, stop: 96, qty: 0, horizon_days: 15, confidence: 0.5, honest_score: null,
    evidence_text: null, downgraded_from: null, downgrade_reason: null, overruled_word: null, overrule_reason: null,
    overruled_by: null, overruled_at: null,
  }],
} as unknown as BrainRun

function page(path: string, owner: boolean) {
  store.set(LOOK_KEY, 'new')
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['plan'], { can_see_real_account: owner, unrestricted: owner, can_manage_plans: owner, features: [] })
  client.setQueryData(['brainLatest', 'nightly'], RUN)
  const html = text(renderToString(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <TradeMindApp ownerConsole={owner} />
      </MemoryRouter>
    </QueryClientProvider>,
  ))
  const asked = client.getQueryCache().getAll().map((q) => String(q.queryKey[0]))
  return { html, asked }
}

const HISTORY_KEYS = ['evt', 'evt-resolve']

describe('who gets the tab', () => {
  it('the owner sees it and it opens from the address', () => {
    expect(page('/trademind/stock/DEMO/analysis', true).html).toContain('data-testid="tab-history"')
    const { html, asked } = page('/trademind/stock/DEMO/analysis?tab=history', true)
    expect(html).toContain('data-testid="research-history"')
    expect(html).not.toContain('data-testid="analysis-answer"')
    expect(asked).toContain('evt')
  })

  it('the history is asked for only when the tab is open', () => {
    expect(page('/trademind/stock/DEMO/analysis', true).asked.filter((k) => HISTORY_KEYS.includes(k))).toEqual([])
  })

  it('a member has no tab, a typed address falls back, and nothing is asked for', () => {
    const { html, asked } = page('/trademind/stock/DEMO/analysis?tab=history', false)
    expect(html).not.toContain('tab-history')
    expect(html).not.toContain('research-history')
    expect(html).toContain('data-testid="analysis-answer"')
    expect(asked.filter((k) => HISTORY_KEYS.includes(k))).toEqual([])
  })

  it('a stock that is not in the latest run still has its history, for the owner', () => {
    const { html } = page('/trademind/stock/OTHERCO/analysis?tab=history', true)
    expect(html).toContain('data-testid="research-history"')
    expect(html).toContain('OTHERCO is not in the brain’s latest run')
    expect(page('/trademind/stock/OTHERCO', true).html).toContain('href="/trademind/stock/OTHERCO/analysis?tab=history"')
    expect(page('/trademind/stock/OTHERCO', false).html).not.toContain('tab=history')
  })
})
