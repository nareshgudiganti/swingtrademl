import { describe, expect, it } from 'vitest'

import type { StockIntelligenceDetail } from '../../../../frontend/src/api/stockIntelligence'
import { CENTRAL } from './central'
import { canSee, SCREENS } from './roles'
import { historyFor, intelDetail, ideaReport, portfolio, PLAN, positionsFor, rowFor } from './select'

const LAST = CENTRAL.sessions[CENTRAL.sessions.length - 1]!
const FIRST = CENTRAL.sessions[0]!

describe('point in time', () => {
  it('history never includes a session after the as-of day', () => {
    const h = historyFor(1001, '2026-11-30', 5)
    expect(h.map((r) => r.session)).toEqual(CENTRAL.sessions.filter((d) => d <= '2026-11-30'))
  })

  it('a position entered after the as-of day does not exist yet', () => {
    expect(positionsFor('owner', '2026-11-30').map((p) => p.id)).not.toContain('p1')
    expect(positionsFor('owner', LAST).map((p) => p.id)).toContain('p1')
  })
})

describe('paper positions follow the trading rules', () => {
  it('a closed position closed for the reason its return says', () => {
    for (const p of positionsFor('owner', LAST).filter((x) => x.exit_session)) {
      if (p.exit_reason === 'target') expect(p.return_pct).toBeGreaterThanOrEqual(PLAN.target_pct)
      if (p.exit_reason === 'stop') expect(p.return_pct).toBeLessThanOrEqual(-PLAN.stop_pct)
    }
  })

  it('demonstrates a target hit, a stop hit and a half-out', () => {
    const ps = positionsFor('owner', LAST)
    expect(ps.some((p) => p.exit_reason === 'target')).toBe(true)
    expect(ps.some((p) => p.exit_reason === 'stop')).toBe(true)
    expect(ps.some((p) => p.half_out_session !== null)).toBe(true)
  })

  it('counts sessions held and never past the 15-session plan', () => {
    for (const p of positionsFor('owner', LAST)) {
      expect(p.sessions_held).toBeGreaterThanOrEqual(0)
      expect(p.sessions_held).toBeLessThanOrEqual(PLAN.max_sessions)
    }
  })
})

describe('one definition of profit and loss', () => {
  it('value = cash + holdings, and realised + unrealised = value − starting cash', () => {
    for (const user of ['owner', 'member', 'tester', 'free'] as const) {
      const s = portfolio(user, LAST)
      expect(s.value).toBeCloseTo(s.cash + s.holdings_value, 2)
      expect(s.realised + s.unrealised).toBeCloseTo(s.value - CENTRAL.starting_cash, 2)
    }
  })

  it('a person with no positions has an empty, untouched book', () => {
    const s = portfolio('free', LAST)
    expect(s.value).toBe(CENTRAL.starting_cash)
    expect(s.equity.every((e) => e.value === CENTRAL.starting_cash)).toBe(true)
  })
})

describe('idea report', () => {
  it('marks an idea pending until its 5 sessions have passed', () => {
    const r = ideaReport(LAST)
    for (const i of r.ideas) {
      const idx = CENTRAL.sessions.indexOf(i.session)
      expect(i.outcome_pct === null).toBe(idx + 5 > CENTRAL.sessions.length - 1)
    }
  })

  it('compares against the every-stock baseline over the same sessions', () => {
    const r = ideaReport(LAST)
    expect(r.finished).toBe(r.ideas.filter((i) => i.outcome_pct !== null).length)
    expect(r.baseline_avg_pct === null).toBe(r.finished === 0)
  })
})

describe('the shipped #390 read contract', () => {
  it('maps the dataset onto StockIntelligenceDetail', () => {
    const d: StockIntelligenceDetail = intelDetail(1001, LAST, 'owner')
    expect(d.identity).toMatchObject({ security_id: 1001, symbol: 'ORBIT1', isin: 'INZZ10010001' })
    expect(d.horizons['5']!.record_history).toHaveLength(CENTRAL.sessions.length)
    expect(d.horizons['15']!.research_only).toBe(true)
    expect(d.horizons['5']!.latest!.actionable).toBe(true)
    expect(d.horizons['15']!.latest!.actionable).toBe(false)
  })

  it('gives members only the 5-day horizon, as the real endpoint does', () => {
    const d = intelDetail(1001, LAST, 'member')
    expect(Object.keys(d.horizons)).toEqual(['5'])
    expect(d.audience).toBe('member')
  })

  it('marks stale prices as stale context', () => {
    expect(intelDetail(1007, LAST, 'owner').context.state).toBe('stale')
    expect(intelDetail(1001, LAST, 'owner').context.state).toBe('fresh')
  })

  it('free plan sees only the last 3 sessions of history', () => {
    expect(intelDetail(1001, LAST, 'free').horizons['5']!.record_history).toHaveLength(3)
  })
})

describe('role visibility', () => {
  it('admin is owner-only; the observatory is owner and tester; reports are not on the free plan', () => {
    expect(SCREENS.filter((s) => canSee('member', s.id)).map((s) => s.id)).not.toContain('admin')
    expect(canSee('tester', 'observatory')).toBe(true)
    expect(canSee('member', 'observatory')).toBe(false)
    expect(canSee('free', 'reports')).toBe(false)
    for (const role of ['owner', 'tester', 'member', 'free'] as const) expect(canSee(role, 'today')).toBe(true)
  })

  it('every row lookup works on the first session too', () => {
    expect(rowFor(1001, FIRST, 5)?.change_pct).toBeNull()
  })
})
