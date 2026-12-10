import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import type { BrainRun } from '../api/types'
import { MarketTodayLine, WhyNotLine, whyNotText } from './RunIntel'

const run = (decisions: unknown[], banner: unknown = { mode: 'DEFENSIVE', headline: 'The market is shaky.' }) =>
  ({ decisions, banner }) as unknown as BrainRun
const idea = (over: Record<string, unknown>) => ({ kind: 'idea', symbol: 'AAA', security_id: 7, word: 'WAIT', reasons: [], ...over })

describe('RunIntel (Portfolio / Reports)', () => {
  it('shows the stored market mode and its reason', () => {
    const html = renderToStaticMarkup(<MarketTodayLine run={run([])} loaded />)
    expect(html).toContain('Market today: Careful.')
    expect(html).toContain('The market is shaky.')
  })

  it('says not available when the run has no mode', () => {
    expect(renderToStaticMarkup(<MarketTodayLine run={run([], { mode: null, headline: null })} loaded />)).toContain('not available')
    expect(renderToStaticMarkup(<MarketTodayLine run={undefined} loaded />)).toContain('not available')
  })

  it("uses the server's why_not text, matched by id", () => {
    const r = run([idea({ why_not: [{ kind: 'weak_sector', text: 'Its sector is weak.', detail: null }] })])
    expect(whyNotText(r, 'RENAMED', 7)).toBe('Its sector is weak.')
    expect(renderToStaticMarkup(<WhyNotLine run={r} symbol="AAA" securityId={7} />)).toContain('Its sector is weak.')
  })

  it('does not borrow another stock by symbol when the id differs', () => {
    expect(whyNotText(run([idea({ why_not: [{ kind: 'weak_sector', text: 'x', detail: null }] })]), 'AAA', 99)).toBeNull()
  })

  it('says not available when the run has no answer for the stock, and nothing for a TRADE', () => {
    expect(renderToStaticMarkup(<WhyNotLine run={run([])} symbol="ZZZ" />)).toContain('not available')
    expect(renderToStaticMarkup(<WhyNotLine run={run([idea({ word: 'TRADE' })])} symbol="AAA" securityId={7} />)).toBe('')
  })
})
