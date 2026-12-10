// C4: the positions screen reads the server's state, judged against the position's OWN stored stop and target.
// The cases are shared with the backend test (backend/tests/fixtures/position_state_cases.json): the server's answer
// for each is stored there, and this file proves the screen words exactly that answer.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import type { DetailedPosition, PositionState } from '../../api/types'
import { levelFor, levelFromState } from './positionLevels'
import { DetailPanel, PositionBar, levelOf, levelsOf } from './PositionParts'

type Case = {
  name: string
  entry_price: number
  price: number
  stop_loss: number | null
  take_profit: number | null
  watch: boolean
  expected_state: PositionState['state']
  stop_basis: 'stored' | 'plan'
  expected: PositionState
}
const fixture = JSON.parse(
  readFileSync(resolve(__dirname, '../../../../backend/tests/fixtures/position_state_cases.json'), 'utf-8'),
) as { cases: Case[] }

const ret = (c: Case) => (c.price / c.entry_price - 1) * 100

const position = (c: Case, withState = true): DetailedPosition =>
  ({
    id: 1,
    symbol: 'C4TEST',
    name: 'C4 Test Ltd',
    quantity: 10,
    entry_price: c.entry_price,
    current_price: c.price,
    has_price: true,
    invested: c.entry_price * 10,
    current_value: c.price * 10,
    unrealized_pnl: (c.price - c.entry_price) * 10,
    unrealized_pnl_pct: c.price / c.entry_price - 1,
    stop_loss: c.stop_loss,
    take_profit: c.take_profit,
    suggestion: c.watch ? 'WATCH' : 'HOLD',
    position_state: withState ? c.expected : undefined,
  }) as unknown as DetailedPosition

describe('the screen words the server state (shared cases)', () => {
  it.each(fixture.cases.map((c) => [c.name, c] as const))('%s', (_name, c) => {
    expect(levelFromState(c.expected, ret(c)).state).toBe(c.expected_state)
    expect(levelOf(position(c)).state).toBe(c.expected_state)
  })

  it('an older server (no position_state) falls back to the plan percentages', () => {
    for (const c of fixture.cases.filter((x) => x.stop_basis === 'plan' && x.expected.target_basis === 'plan')) {
      expect(levelOf(position(c, false)).state).toBe(c.expected_state)
      expect(levelOf(position(c, false))).toEqual(levelFor(ret(c), c.watch))
    }
  })
})

describe('C4: the advice agrees with what the system would do', () => {
  const byName = (n: string) => fixture.cases.find((c) => c.name === n)!

  it('a stored ATR stop at -2.6% reads "Stop reached" at -3% (the old screen said Hold)', () => {
    const c = byName('atr_stop_crossed_at_minus_3')
    expect(levelFor(ret(c)).state).toBe('near_stop') // the plan percentages: not yet at -4%
    const l = levelOf(position(c))
    expect(l.state).toBe('stop')
    expect(l.advice).toContain('−2.6%')
    expect(l.act).toBe(true)
  })

  it('a stored stop at -6% is not "Stop reached" at -4% (the old screen said it was)', () => {
    const c = byName('wide_stop_not_reached_at_minus_4')
    expect(levelFor(ret(c)).state).toBe('stop')
    expect(levelOf(position(c)).state).toBe('hold')
  })

  it('a raised (trailing) stop above the entry still counts and says so', () => {
    const l = levelOf(position(byName('raised_stop_reached')))
    expect(l.state).toBe('stop')
    expect(l.advice).toContain('raised stop at +2.5%')
  })

  it('plan levels are labelled when no stop is stored', () => {
    expect(levelOf(position(byName('plan_near_stop'))).advice).toContain('plan levels, no stop set')
    expect(levelOf(position(byName('atr_stop_crossed_at_minus_3'))).advice).not.toContain('plan levels')
  })

  it('a position nobody has priced is never "Hold"', () => {
    const c = byName('plan_hold')
    const p = { ...position(c), has_price: false, current_price: null, unrealized_pnl_pct: null }
    expect(levelOf(p).state).toBe('no_price')
  })
})

describe('the bar and the detail panel use the position own levels', () => {
  const byName = (n: string) => fixture.cases.find((c) => c.name === n)!

  it('the bar ticks are the stored stop and target', () => {
    const c = byName('atr_stop_crossed_at_minus_3')
    const html = renderToString(<PositionBar pct={ret(c)} lv={levelsOf(position(c))} />)
    expect(html).toContain('−2.6%')
    expect(html).not.toContain('−4%')
    expect(html).toContain('+8%')
  })

  it('a position with no half mark (stored target at or below it) shows no half tick', () => {
    const c = byName('low_target_no_half')
    const html = renderToString(<PositionBar pct={ret(c)} lv={levelsOf(position(c))} />)
    expect(html).not.toContain('+5%')
  })

  it('the detail panel shows the stored stop price, and labels plan levels when none is stored', () => {
    // React marks text joins with <!-- -->; drop them so sentences can be checked whole.
    const render = (c: Case) =>
      renderToString(
        <MemoryRouter>
          <DetailPanel p={position(c)} trailOpen={false} onTrail={() => {}}>
            {null}
          </DetailPanel>
        </MemoryRouter>,
      ).replace(/<!-- -->/g, '')
    const stored = render(byName('atr_stop_crossed_at_minus_3'))
    expect(stored).toContain('₹97.40 (−2.6%)')
    expect(stored).not.toContain('plan levels (no stop set)')
    expect(render(byName('plan_hold'))).toContain('plan levels (no stop set)')
  })
})
