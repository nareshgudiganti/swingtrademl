// #390 S5: the Observatory evidence trace only displays what the shared read returned.
import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import type { IntelHorizonDetail, IntelRecord, StockIntelligenceDetail } from '../api/stockIntelligence'
import { StockTraceView } from './ObservatoryStockTrace'

const text = (html: string) =>
  html.replace(/<!-- -->/g, '').replace(/<[^>]+>/g, ' ').replace(/&#x27;|&apos;/g, "'").replace(/\s+/g, ' ')

const rec = (h: 5 | 10 | 15, over: Partial<IntelRecord> = {}): IntelRecord => ({
  source: 'horizon_record', provenance: { table: 'horizon_records', id: 100 + h, research_config: 'rc1' },
  session_date: '2026-12-04', horizon_days: h, decision: 'TRADE', decision_hidden: false, reason: null, score: 0.7,
  model: { id: h, name: `m${h}`, version: `v${h}` }, policy_code: 'p1', plan: null, revision: 2, research_only: false,
  scan_key: `scan-${h}`, input_cutoff: '2026-12-04T10:00:00', due_session: '2026-12-11', evidence_status: 'available',
  evidence_reason: null, actionable: true, label: 'x', lifecycle: { state: 'in_progress', due_session: '2026-12-11', sessions_elapsed: 1 },
  ...over,
})

const hz = (h: 5 | 10 | 15, latest: IntelRecord | null, over: Partial<IntelHorizonDetail> = {}): IntelHorizonDetail => ({
  horizon_days: h, research_only: false, status: latest ? 'recorded' : 'no_record', latest, latest_is_latest_session: true,
  record_history: latest ? [latest] : [], score_history: [], outcomes: { research_records: [] }, truncated: false, ...over,
})

const detail = (horizons: StockIntelligenceDetail['horizons']): StockIntelligenceDetail => ({
  identity: { security_id: 1, symbol: 'TCS', name: 'Tata Consultancy', status: 'active' },
  context: { state: 'fresh', latest_bar_date: '2026-12-04', latest_close: 1, latest_closed_session: '2026-12-04', source: 's' },
  window: { since: '2026-09-01', until: '2026-12-04', max_sessions: 60, limit_per_list: 20 },
  horizons, limitations: ['Past records only.'], audience: 'owner',
})

const view = (q: Parameters<typeof StockTraceView>[0]['q']) => text(renderToString(<StockTraceView q={q} />))

describe('Observatory stock trace (S5)', () => {
  it('shows three horizons separately with provenance, revision and evidence status', () => {
    const html = view({ data: detail({
      '5': hz(5, rec(5)),
      '10': hz(10, rec(10, { evidence_status: 'unvalidated', actionable: false, research_only: true })),
      '15': hz(15, rec(15, { revision: 1, evidence_status: 'insufficient' })),
    }) })
    for (const h of [5, 10, 15]) {
      expect(html).toContain(`${h}-day`)
      expect(html).toContain(`scan-${h}`)
      expect(html).toContain(`horizon_records #${100 + h}`)
      expect(html).toContain(`m${h} (model ${h}, version v${h})`)
    }
    expect(html).toContain('revision 2 (revised)')
    expect(html).toContain('revision 1 (not revised)')
    expect(html).toContain('Tested, not proven')
    expect(html).toContain('Too little history to judge')
    expect(html).toContain('Past records only.')
    expect(html).toContain('Being tracked')
  })

  it('shows the Brain assessment only when present and invents no score', () => {
    const brain = { source: 'brain_horizon_decision', provenance: { table: 'brain_horizon_decisions', id: 9 }, session_date: '2026-12-04',
      horizon_days: 5, state: 'recorded', word: 'WATCH', score: null, model: { id: 3, name: 'b', version: '1' },
      evidence_status: 'unvalidated', outcome: null, actionable: false, label: 'Brain label' } as const
    const withBrain = view({ data: detail({ '5': hz(5, rec(5), { brain_latest: brain }), '10': hz(10, null), '15': hz(15, null) }) })
    expect(withBrain).toContain('recorded: WATCH')
    expect(withBrain).toContain('brain_horizon_decisions #9')
    const without = view({ data: detail({ '5': hz(5, rec(5, { score: 0.9 })), '10': hz(10, null), '15': hz(15, null) }) })
    expect(without).not.toContain("Brain's own assessment")
    expect(without).not.toContain('0.9')
  })

  it('a 403 hides the section with no error banner; other errors say so', () => {
    const forbidden = renderToString(<StockTraceView q={{ error: { status: 403 } }} />)
    expect(forbidden).toBe('')
    expect(view({ error: { status: 500 } })).toContain('Could not load')
  })

  it('unvalidated items never show actionable words', () => {
    const r = rec(5, { actionable: false, research_only: true, evidence_status: 'unvalidated', decision: null, decision_hidden: true })
    const html = view({ data: detail({ '5': hz(5, r), '10': hz(10, null), '15': hz(15, null) }) })
    expect(html).not.toMatch(/TRADE|Recommendation|\bBUY\b/)
    expect(html).toContain('Research only, not advice')
    const leaked = view({ data: detail({ '5': hz(5, rec(5, { actionable: false, decision: 'TRADE', evidence_status: 'unvalidated' })), '10': hz(10, null), '15': hz(15, null) }) })
    expect(leaked).not.toContain('TRADE')
  })

  it('a no_record horizon shows its own note, not another horizon\'s data', () => {
    const html = view({ data: detail({ '5': hz(5, rec(5)), '10': hz(10, null, { note: 'No model for this horizon yet.' }), '15': hz(15, null) }) })
    const parts = (html.split('10-day')[1] ?? '').split('15-day')[0] ?? ''
    expect(parts).toContain('No record for this stock at this horizon: No model for this horizon yet.')
    expect(parts).not.toContain('scan-5')
    expect(parts).not.toContain('m5')
  })
})
