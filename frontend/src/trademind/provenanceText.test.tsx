// Item 6: the Stock page names, for each score, the model (and that it is research, not validated), the research
// settings and when it was scored. An unregistered model says "model not recorded".
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { afterEach, describe, expect, it } from 'vitest'

import type { IntelRecord, StockIntelligenceDetail } from '../api/stockIntelligence'
import type { TradingRulesDto } from '../api/types'
import { provenanceLines } from './intelLabels'
import { IntelDetailView } from './StockIntelPanel'
import { setTradingRules } from './tradingRules'

const rec = (over: Partial<IntelRecord> = {}): IntelRecord =>
  ({
    source: 'horizon_record',
    provenance: { table: 'horizon_records', id: 1, research_config: 'hz-rules-v1', research_config_sha256: 'a3f9c2d41b7e0000deadbeef', scored_at: '2026-12-04T11:30:00+00:00' },
    session_date: '2026-12-04', horizon_days: 5, decision: 'WATCH', decision_hidden: false, reason: null, score: 0.7,
    model: { id: 1, name: 'swing_classifier', version: 'v2', role: 'final' }, policy_code: null, plan: null, revision: 1,
    research_only: false, scan_key: null, input_cutoff: null, due_session: null, evidence_status: 'unvalidated',
    evidence_reason: null, actionable: false, label: 'Not validated: not advice.', age_sessions: 0, stale: false, ...over,
  }) as IntelRecord

// The rules the other tests load (test-setup.ts), restated here so this file stands alone.
const TEST_RULES: TradingRulesDto = {
  research: {
    version: 'hz-rules-v1',
    sha256: 'test',
    horizons: [{ horizon: 5, target_pct: 0.02, stop_pct: 0.04, half_out_pct: null, max_sessions: 5, research_only: false }],
  },
  brain_plan: { target_pct: 0.08, stop_pct: 0.04, half_out_pct: 0.05, max_sessions: 15 },
  risk_limits: { max_drawdown_pct: 0.15 },
  trial: { start: '2026-10-14', min_sessions: 15, sessions_so_far: 0 },
  calendar: { holidays: [] },
}

afterEach(() => setTradingRules(TEST_RULES))

describe('provenanceLines', () => {
  it('names the model as a research model that is not validated, the settings with a short fingerprint, and the time in India', () => {
    expect(provenanceLines(rec())).toEqual([
      'Model: swing_classifier v2 · research model, not validated · registry role: final',
      'Research settings: hz-rules-v1 (a3f9c2d4)',
      'Scored 4 Dec 2026, 5:00 pm IST',
    ])
  })

  it('says "model not recorded" for a model that is not in the registry, naming what the record itself says', () => {
    const lines = provenanceLines(rec({ model: { id: 9, name: 'ghost_model', version: 'v1', role: null } }))
    expect(lines[0]).toBe('Model not recorded (the record names ghost_model v1, which is not in the model registry)')
    expect(provenanceLines(rec({ model: { id: null, name: null, version: null, role: null } }))[0]).toBe('Model not recorded')
  })

  it('says "validated" only for a model on the served validated list', () => {
    const entry = { model_name: 'swing_classifier', model_version: 'v2', model_id: null, horizon_days: 5, label_kind: 'endpoint', target_pct: 0.02, stop_pct: 0.04, policy_code: 'h5-policy-v1', evidence_path: 'x', evidence_sha256: 'x', approved_on: '2026-12-09' }
    setTradingRules({ ...TEST_RULES, validated_models: [entry] })
    expect(provenanceLines(rec())[0]).toBe('Model: swing_classifier v2 · validated · registry role: final')
    setTradingRules({ ...TEST_RULES, validated_models: [{ ...entry, model_version: 'v3' }] })
    expect(provenanceLines(rec())[0]).toContain('not validated')
  })

  it('says what is not recorded for the settings and the time', () => {
    const lines = provenanceLines(
      rec({ provenance: { table: 'horizon_records', id: 1, research_config: null, research_config_sha256: null } as unknown as IntelRecord['provenance'] }),
    )
    expect(lines.slice(1)).toEqual(['Research settings: not recorded', 'Scored: time not recorded'])
  })

  it('leaves the settings line out when the response carries no research settings (a member)', () => {
    const lines = provenanceLines(rec({ provenance: { table: 'horizon_records', id: 1, scored_at: '2026-12-04T11:30:00Z' } }))
    expect(lines).toHaveLength(2)
    expect(lines.some((l) => l.startsWith('Research settings'))).toBe(false)
  })
})

describe('the Stock page shows it under each horizon score', () => {
  const detail = (latest: IntelRecord) =>
    ({
      identity: { security_id: 7, symbol: 'KEI', name: 'KEI', status: 'active' },
      context: { state: 'fresh', latest_bar_date: '2026-12-04', latest_close: 1, latest_closed_session: '2026-12-04', source: 'candles' },
      horizons: { '5': { horizon_days: 5, research_only: false, status: 'recorded', latest, record_history: [], score_history: [], outcomes: {}, latest_is_latest_session: true } },
      limitations: [],
    }) as unknown as StockIntelligenceDetail

  it('prints the three lines', () => {
    const qc = new QueryClient()
    const out = renderToString(
      <QueryClientProvider client={qc}>
        <IntelDetailView detail={detail(rec())} />
      </QueryClientProvider>,
    ).replace(/<!-- -->/g, '')
    expect(out).toContain('research model, not validated')
    expect(out).toContain('Research settings: hz-rules-v1 (a3f9c2d4)')
    expect(out).toContain('Scored 4 Dec 2026, 5:00 pm IST')
  })

  it('does not print the settings line for a member record', () => {
    const qc = new QueryClient()
    const member = rec({ provenance: { table: 'horizon_records', id: 1, scored_at: '2026-12-04T11:30:00Z' } })
    const out = renderToString(
      <QueryClientProvider client={qc}>
        <IntelDetailView detail={detail(member)} />
      </QueryClientProvider>,
    ).replace(/<!-- -->/g, '')
    expect(out).not.toContain('Research settings')
    expect(out).toContain('Scored 4 Dec 2026, 5:00 pm IST')
  })
})
