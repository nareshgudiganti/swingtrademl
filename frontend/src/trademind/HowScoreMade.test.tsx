import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import type { IntelRecord } from '../api/stockIntelligence'
import source from './HowScoreMade.tsx?raw'
import { HowScoreMadeView, howScoreLines } from './HowScoreMade'

// Fictional record.
const rec = (over: Partial<IntelRecord> = {}): IntelRecord =>
  ({
    source: 'horizon_record', provenance: { table: 't', id: 1, scored_at: '2026-12-09T11:30:00Z', research_config: 'rc1', research_config_sha256: 'abcdef1234567890' },
    session_date: '2026-12-09', horizon_days: 5, decision: 'WAIT', decision_hidden: false, reason: 'Below the buy level.', score: 0.845,
    model: { id: 1, name: 'swing_a', version: 'v1', role: 'prod' }, policy_code: null, plan: null, revision: 1, research_only: false, scan_key: null,
    input_cutoff: null, due_session: null, evidence_status: 'unvalidated', evidence_reason: 'no paper trial yet', actionable: false, label: 'x', ...over,
  }) as IntelRecord

describe('How this score was made', () => {
  it('shows stored value, rounding, rank-not-chance, model, proof and the separate decision line', () => {
    const text = howScoreLines(rec()).join('\n')
    expect(text).toContain('Saved value 0.8450')
    expect(text).toContain('shown as 84 out of 100')
    expect(text).toContain('not a chance of profit')
    expect(text).toContain('swing_a v1')
    expect(text).toContain('Evidence is missing')
    expect(text).toContain('a separate step from the score): WAIT. Below the buy level.')
  })
  it('says plainly that contributions are not available and that no score was saved', () => {
    const text = howScoreLines(rec({ score: null })).join('\n')
    expect(text).toContain('none was saved')
    expect(text).toContain('not available (the server does not send it')
  })
  it('does not show a hidden decision', () => {
    expect(howScoreLines(rec({ decision_hidden: true, decision: 'TRADE' })).join('\n')).not.toContain('TRADE')
  })
  it('renders per horizon and nothing when empty; no local calculation or write', () => {
    expect(renderToStaticMarkup(<HowScoreMadeView records={[]} />)).toBe('')
    expect(renderToStaticMarkup(<HowScoreMadeView records={[{ h: 5, r: rec() }]} />)).toContain('5-day score')
    expect(source).not.toMatch(/Math\.(round|floor)|method:/)
  })
})
