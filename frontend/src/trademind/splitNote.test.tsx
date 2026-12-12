// #464 step 0 on screen: the data checks' split note, in the corporate-actions block's own words. Fictional data.
import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import type { IntelCorporateActions, IntelDataChecks, IntelSplitNote } from '../api/stockIntelligence'
import { SplitNoteLine, StockDataChecks } from './StockDataChecks'
import { CorporateActionsBlock } from './StockProfileFlows'
import { kindFromRatio, unadjustedSentence } from './splitText'

const clean = (h: string) => h.replace(/<!-- -->/g, '')
const note = (over: Partial<IntelSplitNote> = {}): IntelSplitNote => ({ state: 'unadjusted_split', ex_date: '2026-11-20', ratio: '2-for-1 split', sessions_left: 180, text: 'x', ...over })

describe('split note line', () => {
  it('an unadjusted split is named with its day, and says recent score changes may not be real', () => {
    const h = clean(renderToString(<SplitNoteLine note={note()} />))
    expect(h).toContain('Price history not adjusted for a split on 20 Nov.')
    expect(h).toContain('Recent score changes may not be real.')
  })
  it('a bonus says bonus', () => {
    expect(clean(renderToString(<SplitNoteLine note={note({ ratio: '1:1 bonus' })} />))).toContain('not adjusted for a bonus on 20 Nov.')
    expect(kindFromRatio(null)).toBe('split')
  })
  it('unknown says "can\'t tell", never fine', () => {
    const h = clean(renderToString(<SplitNoteLine note={note({ state: 'unknown', ex_date: null, ratio: null, sessions_left: null, text: null })} />))
    expect(h).toContain("can&#x27;t tell")
    expect(h).not.toMatch(/\bok\b|fine|adjusted for a/i)
  })
  it('ok, absent and an older server say nothing', () => {
    expect(renderToString(<SplitNoteLine note={note({ state: 'ok', ex_date: null })} />)).toBe('')
    expect(renderToString(<SplitNoteLine note={undefined} />)).toBe('')
    expect(renderToString(<SplitNoteLine note={null} />)).toBe('')
  })
})

describe('one wording on the page', () => {
  const ca: IntelCorporateActions = {
    as_of: '2026-12-09', status: 'listed', dividend_note: 'n', items: [],
    price_history_flags: [{ kind: 'split', ex_date: '2026-11-20', text: 't', note: 'The stored prices still carry the drop.' }],
    price_history_status: 'not_adjusted',
  }
  it('the corporate-actions flag and the data checks use the same sentence', () => {
    const sentence = unadjustedSentence('split', '2026-11-20')
    expect(clean(renderToString(<CorporateActionsBlock ca={ca} />))).toContain(sentence)
    const checks = { session: '2026-12-09', data_quality: null, eligibility: null, split_note: note() } as IntelDataChecks
    expect(clean(renderToString(<StockDataChecks checks={checks} />))).toContain(sentence)
  })
  it('shows for a member version of the data checks too', () => {
    const checks = { audience: 'member', session: '2026-12-09', data_quality: null, eligibility: { status: 'eligible', reasons: [], details: [] }, split_note: note() } as IntelDataChecks
    expect(clean(renderToString(<StockDataChecks checks={checks} />))).toContain('Price history not adjusted for a split on 20 Nov.')
  })
})
