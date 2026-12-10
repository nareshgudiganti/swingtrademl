import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import type { IntelRecord, StockIntelligenceDetail } from '../api/stockIntelligence'
import { ScoreExplainView, explainLines, savedContributions } from './ScoreExplainBox'

const rec = (over: Partial<IntelRecord> = {}): IntelRecord =>
  ({
    session_date: '2026-12-09', input_cutoff: '2026-12-09', score: 0.6234, horizon_days: 5,
    model: { id: 1, name: 'ficto-swing', version: 'v3' }, provenance: { table: 'horizon_records', id: 5, scored_at: '2026-12-09T11:30:00+00:00' },
    evidence_status: 'unvalidated', evidence_reason: null, ...over,
  }) as unknown as IntelRecord
const clean = (s: string) => s.replace(/<!-- -->/g, '')

describe('how this score was made (#308)', () => {
  it('gives model, version, time, rounding and what the number is not', () => {
    const t = explainLines(rec()).join('\n')
    expect(t).toContain('Score 62 out of 100: a ranking number, not a chance of profit.')
    expect(t).toContain('saved value 0.6234 is shown to the nearest whole point')
    expect(t).toContain('Model: ficto-swing v3.')
    expect(t).toMatch(/Saved 9 Dec 2026, 5:00 pm IST/)
    expect(t).toContain('Evidence: Tested, not proven.')
  })
  it('says evidence is missing where it is, and never invents contributions', () => {
    const t = explainLines(rec({ evidence_status: 'missing', evidence_reason: 'no past results for this model' })).join('\n')
    expect(t).toContain('Evidence missing: No proof on record (no past results for this model).')
    expect(t).toContain('factor-by-factor breakdown was not saved')
    expect(savedContributions(rec())).toBeNull()
  })
  it('lists contributions only when the saved record carries them', () => {
    const r = { ...rec(), contributions: [{ name: 'trend', value: 0.12 }, { name: 'volume', value: -0.03 }] } as IntelRecord
    expect(explainLines(r).join('\n')).toContain('What moved it: trend +0.12, volume -0.03.')
  })
  it('no score and no record are explicit', () => {
    expect(explainLines(rec({ score: null })).join('\n')).toContain('No score was saved')
    const d = { horizons: { '5': { latest: rec() }, '10': { latest: null } }, audience: 'owner' } as unknown as StockIntelligenceDetail
    const h = clean(renderToString(<ScoreExplainView detail={d} />))
    expect(h).toContain('How this score was made')
    expect(h).toContain('No saved 10-day prediction')
  })
})
