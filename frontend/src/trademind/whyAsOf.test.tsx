import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import type { BrainDecision, BrainWhy } from '../api/types'
import { WhyAsOfLines } from './WhyAsOfLines'
import { whyAsOf } from './whyAsOf'

const live = (word: string, overruled: string | null = null) => ({ word, overruled_word: overruled }) as unknown as BrainDecision
const why = (nightly: BrainWhy['nightly'], at: string | null = '2026-12-10T14:32:05.123+05:30') =>
  ({ answered_as_of: at, nightly }) as BrainWhy

describe('INT-06 E4: a live WHY answer says when it answered and when last night said otherwise', () => {
  it('shows the time in IST and no note when last night said the same word', () => {
    const r = whyAsOf(why({ word: 'WATCH', run_id: 'n1' }), live('WATCH'))
    expect(r.asOf).toBe('Answer as of now (14:32 IST)')
    expect(r.note).toBeNull()
  })

  it('adds a plain note when last night said a different word', () => {
    const r = whyAsOf(why({ word: 'WATCH', run_id: 'n1' }), live('TRADE'))
    expect(r.note).toBe('Last night\u2019s decision was WATCH; this live answer may differ because prices moved.')
  })

  it('compares against the owner\u2019s overrule when there is one (the final word)', () => {
    expect(whyAsOf(why({ word: 'WAIT', run_id: 'n1' }), live('TRADE', 'WAIT')).note).toBeNull()
  })

  it('adds no note when the stock was not in the nightly run', () => {
    expect(whyAsOf(why(null), live('TRADE')).note).toBeNull()
    expect(whyAsOf(why(undefined), live('TRADE')).note).toBeNull()
  })

  it('an older server answer (no fields) shows nothing', () => {
    expect(whyAsOf({} as BrainWhy, live('TRADE'))).toEqual({ asOf: null, note: null })
  })

  it('renders the lines, and nothing at all when there is nothing to say', () => {
    const html = renderToStaticMarkup(<WhyAsOfLines why={why({ word: 'WATCH', run_id: 'n1' })} decision={live('TRADE')} />)
    expect(html).toContain('Answer as of now (14:32 IST)')
    expect(html).toContain('Last night’s decision was WATCH')
    expect(renderToStaticMarkup(<WhyAsOfLines why={{} as BrainWhy} decision={live('TRADE')} />)).toBe('')
  })
})
