import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import adminSource from './AdminUsers.tsx?raw'
import pageSource from './AdminSplitSteps.tsx?raw'
import { SplitStepsView, type SplitReport } from './AdminSplitSteps'

const DATA: SplitReport = {
  as_of: '2026-12-01',
  lookback_sessions: 252,
  rule: 'A split or bonus is ‘not adjusted’ when the stored price on its ex-date drops by the action’s own ratio (within 15%).',
  note: 'Read-only. No scores, trades or prices are changed.',
  checked: 5,
  adjusted: 2,
  unclear: 1,
  no_prices: 1,
  stocks: [
    {
      symbol: 'RELIANCE',
      ex_date: '2026-11-12',
      action: '2-for-1 split',
      source: 'corporate_actions',
      status: 'unadjusted',
      prev_close: 2800,
      ex_close: 1405,
      sessions_since: 14,
      sessions_left: 238,
      message: 'RELIANCE: 2-for-1 split on 12 Nov 2026; stored prices are not adjusted, so its scores may be distorted for about 238 more sessions.',
    },
  ],
}

describe('admin split steps (#464)', () => {
  it('is a tab of the admin screen and calls only the read route', () => {
    expect(adminSource).toContain('<AdminSplitSteps')
    expect(adminSource).toContain('Split prices')
    expect(pageSource).toContain("'/admin/console/split-steps'")
    expect(pageSource).not.toMatch(/method:\s*'(PUT|POST|DELETE|PATCH)'/)
  })
  it('shows each affected stock in plain English with the price step and sessions left', () => {
    const html = renderToStaticMarkup(<SplitStepsView data={DATA} />)
    expect(html).toContain('RELIANCE')
    expect(html).toContain('2-for-1 split')
    expect(html).toContain('12 Nov 2026')
    expect(html).toContain('₹2800 → ₹1405')
    expect(html).toContain('about 238 more sessions')
    expect(html).toContain('1 Dec 2026')
    expect(html).toContain('within 15%')
    expect(html).toContain('5 recorded splits and bonuses checked')
    expect(html).not.toContain('<button')
  })
  it('says so plainly when no stock is affected', () => {
    const html = renderToStaticMarkup(<SplitStepsView data={{ ...DATA, stocks: [] }} />)
    expect(html).toContain('No stock has an unadjusted split or bonus in its last 252 sessions.')
  })
})
