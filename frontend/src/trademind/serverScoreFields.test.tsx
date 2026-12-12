// Post-release contract item 2 (#933): the stock profile reads the score move, the trend and the Buy level from the
// server's fields; nothing is worked out in the browser. Fictional data.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import type { BrainDecision, BrainRun, ScoreTrend } from '../api/types'
import stockPartsSource from './stockParts.tsx?raw'
import { Glance, buyLevel, trendDirection, trendWords } from './stockParts'
import { ACTIONABLE } from './recommendationFixtures'

const trend = (kind: ScoreTrend['kind'], days: number | null = 5, points: number | null = 4): ScoreTrend => ({ kind, days, points })

describe('trend words come from the server trend', () => {
  it('up days, up and down points, steady, and none', () => {
    expect(trendWords(trend('up_days', 3, null))).toBe('▲ up 3 days in a row')
    expect(trendWords(trend('delta_up', 5, 4))).toBe('▲ up 4 points over 5 days')
    expect(trendWords(trend('delta_down', 5, -3))).toBe('▼ down 3 points over 5 days')
    expect(trendWords(trend('steady', 5, 0))).toBe('steady over the last days')
    expect(trendWords(trend(null, null, null))).toBeNull()
    expect(trendWords(undefined)).toBeNull() // an older server: no trend, nothing worked out here
  })
  it('direction: up, down, otherwise 0', () => {
    expect(trendDirection(trend('up_days'))).toBe(1)
    expect(trendDirection(trend('delta_up'))).toBe(1)
    expect(trendDirection(trend('delta_down'))).toBe(-1)
    expect(trendDirection(trend('steady'))).toBe(0)
    expect(trendDirection(null)).toBe(0)
  })
})

describe('Buy level is the server value, "not recorded" otherwise', () => {
  const d = (over: Partial<BrainDecision>) => ({ reasons: ['The score is 71 against a buy level of 60.'], ...over }) as BrainDecision
  it('reads buy_level.value and never the reason text', () => {
    expect(buyLevel(d({ buy_level: { value: 62, source: 'stored_reason' } }))).toBe(62)
    expect(buyLevel(d({ buy_level: { value: null, source: null } }))).toBeNull()
    expect(buyLevel(d({}))).toBeNull() // the sentence names 60, but the screen no longer reads it out
  })
  it('stockParts no longer works out a move or reads the buy level from text', () => {
    expect(stockPartsSource).not.toMatch(/buy level\(\?: of/)
    expect(stockPartsSource).not.toContain('export function trendText')
  })
})

describe('the glance card', () => {
  const decision = (over: Record<string, unknown> = {}) =>
    ({
      id: 1, run_id: 'r1', symbol: 'FICTO', kind: 'idea', recommendation: ACTIONABLE, word: 'TRADE', reasons: ['r'], qty: 1, horizon_days: 15,
      confidence: 0.71, score_source: 'model', honest_score: null, evidence_text: null, downgraded_from: null, downgrade_reason: null,
      overruled_word: null, overrule_reason: null, overruled_by: null, overruled_at: null, ...over,
    }) as unknown as BrainDecision
  const run = (d: BrainDecision) => ({ run_id: 'r1', started_at: '2026-12-08T13:20:00Z', as_of: '2026-12-08', decisions: [d], banner: { mode: 'NORMAL', headline: '' } }) as unknown as BrainRun
  const render = (d: BrainDecision, t?: ScoreTrend | null) =>
    renderToString(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <Glance decision={d} run={run(d)} trail={[]} trend={t} idea={null} />
        </MemoryRouter>
      </QueryClientProvider>,
    ).replace(/<!-- -->/g, '')

  it('rising mark and the Buy level from the server fields', () => {
    const html = render(decision({ buy_level: { value: 60, source: 'stored_reason' } }), trend('delta_up'))
    expect(html).toContain('▲ rising')
    expect(html).toContain('Buy level: 60')
  })
  it('easing mark for a downward trend', () => {
    expect(render(decision(), trend('delta_down', 5, -4))).toContain('▼ easing')
  })
  it('no mark for steady, none, or an older server; the Buy level says not recorded', () => {
    for (const t of [trend('steady'), trend(null, null, null), undefined]) {
      const html = render(decision({ buy_level: { value: null, source: null } }), t)
      expect(html).not.toContain('rising')
      expect(html).not.toContain('easing')
      expect(html).toContain('Buy level: not recorded')
    }
  })
})
