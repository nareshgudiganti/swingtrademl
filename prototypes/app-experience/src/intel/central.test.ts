import { describe, expect, it } from 'vitest'

import { CENTRAL } from './central'

const C = CENTRAL
const ids = new Set(C.securities.map((s) => s.security_id))

describe('one identity per company', () => {
  it('has unique ids, symbols and ISINs', () => {
    expect(ids.size).toBe(C.securities.length)
    expect(new Set(C.securities.map((s) => s.symbol)).size).toBe(C.securities.length)
    expect(new Set(C.securities.map((s) => s.isin)).size).toBe(C.securities.length)
  })

  it('uses only invented symbols and ISINs (digit in the symbol, INZZ prefix)', () => {
    for (const s of C.securities) {
      expect(s.symbol).toMatch(/^[A-Z]+\d$/)
      expect(s.isin).toMatch(/^INZZ\d{8}$/)
      for (const f of s.former_symbols) expect(f).toMatch(/^[A-Z]+\d$/)
    }
  })

  it('every row on every screen points at a known security_id', () => {
    const refs = [
      ...C.intel.map((r) => r.security_id),
      ...C.positions.map((p) => p.security_id),
      ...C.watchlist.map((w) => w.security_id),
      ...C.groww.flatMap((g) => (g.match.security_id === null ? [] : [g.match.security_id])),
    ]
    for (const r of refs) expect(ids.has(r)).toBe(true)
  })

  it('shows a rename: a former symbol that a broker row still uses', () => {
    const renamed = C.securities.find((s) => s.former_symbols.length > 0)!
    expect(renamed).toBeDefined()
    expect(C.groww.some((g) => g.match.how === 'former_symbol' && g.match.security_id === renamed.security_id)).toBe(true)
  })
})

describe('sessions and history', () => {
  it('has ten trading sessions, no weekend and no holiday', () => {
    expect(C.sessions).toHaveLength(10)
    for (const d of C.sessions) {
      const day = new Date(`${d}T00:00:00Z`).getUTCDay()
      expect(day).not.toBe(0)
      expect(day).not.toBe(6)
      expect(C.holidays).not.toContain(d)
    }
    expect([...C.sessions].sort()).toEqual(C.sessions)
  })

  it('has a 5-day row for every stock on every session, and a market day for every session', () => {
    for (const d of C.sessions) {
      expect(C.intel.filter((r) => r.session === d && r.horizon === 5)).toHaveLength(C.securities.length)
      expect(C.market.filter((m) => m.session === d)).toHaveLength(1)
    }
  })

  it('ranks the scored stocks 1..n on each session and leaves unscored ones unranked', () => {
    for (const d of C.sessions) {
      const rows = C.intel.filter((r) => r.session === d && r.horizon === 5)
      const scored = rows.filter((r) => r.score !== null)
      expect(scored.map((r) => r.rank).sort((a, b) => a! - b!)).toEqual(scored.map((_, i) => i + 1))
      for (const r of rows.filter((x) => x.score === null)) {
        expect(r.rank).toBeNull()
        expect(r.word).toBeNull()
        expect(r.no_score_reason).toBeTruthy()
      }
    }
  })
})

describe('provenance', () => {
  it('every row names a model that was in use (or in research) on that session', () => {
    for (const r of C.intel) {
      const m = C.models.find((x) => x.model_id === r.model_id)!
      expect(m, r.model_id).toBeDefined()
      expect(m.horizon).toBe(r.horizon)
      if (m.used_from) expect(r.session >= m.used_from).toBe(true)
      if (m.used_until) expect(r.session <= m.used_until).toBe(true)
      expect(r.research_only).toBe(m.status === 'research')
    }
  })

  it('switches the 5-day model inside the window, so history shows two models', () => {
    expect(new Set(C.intel.filter((r) => r.horizon === 5).map((r) => r.model_id)).size).toBe(2)
  })

  it('every model has evidence', () => {
    for (const m of C.models) expect(C.evidence.some((e) => e.evidence_id === m.evidence_id)).toBe(true)
  })
})

describe('decisions only move toward caution', () => {
  it('no TRADE on a DEFENSIVE or NO_NEW_TRADES session, and no TRADE from a research model', () => {
    for (const m of C.market.filter((x) => x.mode !== 'NORMAL')) {
      expect(C.intel.filter((r) => r.session === m.session && r.word === 'TRADE')).toEqual([])
    }
    expect(C.intel.filter((r) => r.research_only && r.word === 'TRADE')).toEqual([])
  })

  it('a stock with stale prices is never a TRADE on that session', () => {
    for (const r of C.intel) if (r.missing.includes('prices')) expect(r.word).not.toBe('TRADE')
  })
})

describe('missing-data states are present to demonstrate', () => {
  const last = C.sessions[C.sessions.length - 1]!
  const today = C.intel.filter((r) => r.session === last && r.horizon === 5)
  it('has a stock with no fundamentals, one with stale prices and one the model cannot score yet', () => {
    expect(today.some((r) => r.missing.includes('fundamentals'))).toBe(true)
    expect(today.some((r) => r.missing.includes('prices'))).toBe(true)
    expect(today.some((r) => r.score === null)).toBe(true)
  })

  it('has an unmatched broker holding and one that needs the person to confirm', () => {
    expect(C.groww.some((g) => g.match.how === 'unmatched')).toBe(true)
    expect(C.groww.some((g) => g.match.how === 'name_needs_confirm')).toBe(true)
  })
})
