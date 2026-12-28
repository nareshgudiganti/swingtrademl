// Item 7: the owner's profile shows the data-quality parts and the eligibility result as of the profile's own day.
// A part the server could not read, or an older server, says "not available"; a member never sees the section.
import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import type { IntelDataChecks, StockIntelligenceDetail } from '../api/stockIntelligence'
import { ProfileStates } from './StockDataChecks'
import { IntelDetailView } from './StockIntelPanel'

const part = (name: string, ok = true, reason = 'fine') => ({ name, score: ok ? 1 : 0.7, penalty: ok ? 0 : 0.3, ok, reason })
const NAMES = ['freshness', 'completeness', 'plausibility', 'consistency', 'corporate_action_integrity']
const checks = (over: Partial<IntelDataChecks> = {}): IntelDataChecks => ({
  session: '2026-11-25',
  data_quality: { symbol: 'X', as_of: '2026-11-25T18:30:00+05:30', score: 0.95, fresh: true, last_bar_date: '2026-11-25', components: NAMES.map((n) => part(n)) },
  eligibility: { status: 'eligible', reasons: [], details: [] },
  ...over,
})
const detail = (audience: 'owner' | 'member', data_checks?: IntelDataChecks | null): StockIntelligenceDetail =>
  ({
    identity: { security_id: 1, symbol: 'X', name: 'X Ltd', status: 'active' },
    context: { state: 'fresh', latest_bar_date: '2026-11-25', latest_close: 100, latest_closed_session: '2026-11-25', source: 'candles' },
    window: { since: '2026-10-26', until: '2026-11-25', max_sessions: 90, limit_per_list: 30 },
    horizons: {},
    limitations: [],
    audience,
    ...(data_checks === undefined ? {} : { data_checks }),
  }) as unknown as StockIntelligenceDetail
const draw = (d: StockIntelligenceDetail) => renderToString(<IntelDetailView detail={d} />).replace(/<!-- -->/g, '')

describe('owner data checks on the stock profile', () => {
  it('shows the quality score, all five named parts and an eligible result, for the profile\'s trading day', () => {
    const out = draw(detail('owner', checks()))
    expect(out).toContain('Data checks (trading day 25 Nov)')
    expect(out).toContain('Price data quality: 95 out of 100')
    for (const n of NAMES) expect(out).toContain(`data-testid="dq-${n}"`)
    expect(out).toContain('Prices are up to date')
    expect(out).toContain('The brain would consider this stock for a new idea.')
    expect(out).toContain('For information only. The brain makes its own decisions')
  })

  it('names a failing part and each refusal reason in plain words', () => {
    const out = draw(
      detail('owner', checks({
        data_quality: { symbol: 'X', as_of: null, score: 0.7, fresh: false, last_bar_date: '2026-11-18',
          components: NAMES.map((n) => (n === 'freshness' ? part(n, false, 'Newest price is 5 days old.') : part(n))) },
        eligibility: { status: 'not_eligible', reasons: [{ code: 'DATA_NOT_FRESH', text: 'Its prices are old, incomplete or look wrong, so they are not trusted today.' }], details: ['Newest price is 5 days old.'] },
      })),
    )
    expect(out).toContain('Price data quality: 70 out of 100 (the prices are not trusted today)')
    expect(out).toMatch(/<strong>Problem<\/strong> · Prices are up to date/)
    expect(out).toContain('The brain would not consider this stock for a new idea')
    expect(out).toContain('Its prices are old, incomplete or look wrong')
  })

  it('says the brain does not look at a stock nobody follows (never "eligible")', () => {
    const out = draw(detail('owner', checks({ eligibility: { status: 'not_followed', reasons: [], details: ['It is not on any list.'] } })))
    expect(out).toContain('The brain does not look at this stock.')
    expect(out).not.toContain('would consider')
  })

  it('shows "Not available." for a part the server could not read, and for an older server', () => {
    const half = draw(detail('owner', checks({ data_quality: null })))
    expect(half).toContain('Price data quality: Not available.')
    expect(half).toContain('The brain would consider this stock')
    const old = draw(detail('owner'))
    expect(old).toContain('Price data quality: Not available.')
    expect(old).toContain('Would the brain consider it: Not available.')
    expect(draw(detail('owner', null))).toContain('Would the brain consider it: Not available.')
  })

  it('never shows the section to a member', () => {
    expect(draw(detail('member', checks()))).not.toContain('Data checks')
    expect(draw(detail('member'))).not.toContain('intel-data-checks')
  })
})

describe('member data checks on the stock profile (D16)', () => {
  const memberChecks = (status: 'eligible' | 'not_eligible' | 'not_covered'): IntelDataChecks => ({
    audience: 'member',
    session: '2026-11-25',
    data_quality: {
      symbol: 'X',
      as_of: '2026-11-25T18:30:00+05:30',
      score: 0.95,
      fresh: true,
      last_bar_date: '2026-11-25',
      components: NAMES.map((n) => ({ name: n, score: 1, penalty: 0, ok: true })),
    },
    eligibility: { status, reasons: [], details: [] },
  })

  it('shows the named parts, a plain result and the display-only note, with no reasons', () => {
    const out = draw(detail('member', memberChecks('eligible')))
    expect(out).toContain('Data checks (trading day 25 Nov)')
    expect(out).toContain('Price data quality: 95 out of 100')
    for (const n of NAMES) expect(out).toContain(`data-testid="dq-${n}"`)
    expect(out).toContain('This stock is open to new ideas.')
    expect(out).toContain('For information only. It describes the price data')
    expect(out).not.toContain('brain')
  })

  it('says "not covered" for a stock that is not scanned, never how stocks are chosen', () => {
    const out = draw(detail('member', memberChecks('not_covered')))
    expect(out).toContain('This stock is not covered.')
    expect(out.toLowerCase()).not.toMatch(/brain|watchlist|scan/)
  })

  it('stale: says the prices are out of date and gives the latest price date', () => {
    const c = memberChecks('eligible')
    c.data_quality = { ...c.data_quality!, fresh: false, last_bar_date: '2026-11-20' }
    const out = draw(detail('member', c))
    expect(out).toContain('out of date')
    expect(out).toContain('20 Nov')
  })

  it('unavailable: no data is "Not available", never a zero score', () => {
    const out = draw(detail('member', { audience: 'member', session: '2026-11-25', data_quality: null, eligibility: null }))
    expect(out).toContain('Price data quality: Not available.')
    expect(out).not.toContain('0 out of 100')
    expect(out).toContain('Idea check: Not available.')
  })

  it('failed eligibility: data is there, the stock fails a rule, with a plain reason', () => {
    const c = memberChecks('not_eligible')
    c.eligibility = { status: 'not_eligible', reasons: [{ code: 'event_window', text: 'Results are close.' }], details: [] }
    const out = draw(detail('member', c))
    expect(out).toContain('not open to new ideas right now')
    expect(out).toContain('Results are close.')
    expect(out).toContain('95 out of 100')
  })
})

describe('profile states for a member (D24)', () => {
  const mc = (status: 'eligible' | 'not_covered'): IntelDataChecks => ({
    audience: 'member',
    session: '2026-11-25',
    data_quality: null,
    eligibility: { status, reasons: [], details: [] },
  })
  const withStates = (states: StockIntelligenceDetail['states'], c: IntelDataChecks) => {
    const d = detail('member', c)
    d.states = states
    return draw(d)
  }
  const base = { resolved: 'yes', coverage: 'covered', score: 'available', freshness: 'fresh' } as const

  it('resolved and covered, with a score and fresh prices', () => {
    const out = withStates(base, mc('eligible'))
    expect(out).toContain('This stock is on the supported list.')
    expect(out).toContain('This stock is open to new ideas.') // the data check already says it, so the state does not repeat it
    expect(out).toContain('A 5-day score is on file')
    expect(out).toContain('Prices are up to date (latest: 25 Nov).')
  })
  it('not covered', () => {
    expect(withStates({ ...base, coverage: 'not_covered' }, mc('not_covered'))).toContain('This stock is not covered.')
  })
  it('score unavailable is said plainly, never shown as zero', () => {
    const out = withStates({ ...base, score: 'unavailable' }, mc('eligible'))
    expect(out).toContain('No 5-day score is on file for this stock in the last 30 trading days.')
    expect(out).not.toContain('A 5-day score is on file.')
  })
  it('stale and missing prices are told apart', () => {
    expect(withStates({ ...base, freshness: 'stale' }, mc('eligible'))).toContain(
      'Prices are out of date: the latest on file is 25 Nov.',
    )
    expect(withStates({ ...base, freshness: 'no_prices' }, mc('eligible'))).toContain('no prices on file')
  })
  it('an older server without states shows none of these lines', () => {
    expect(draw(detail('member', mc('eligible')))).not.toContain('profile-states')
  })
  it('covered, with no data check to say so: the state says it', () => {
    const d = detail('member')
    d.states = base
    expect(draw(d)).toContain('This stock is covered.')
  })
  it('the owner sees the states too', () => {
    const d = detail('owner', checks())
    d.states = base
    const out = draw(d)
    expect(out).toContain('profile-states')
    expect(out).toContain('A 5-day score is on file.')
    expect(out).toContain('Data checks (trading day 25 Nov)') // the owner's own section is unchanged
  })
  it('a stock with no data checks at all still shows its states (the main D24 case)', () => {
    const d = detail('member') // no data_checks key: not covered, no prices, or an older server
    d.states = { resolved: 'yes', coverage: 'not_covered', score: 'unavailable', freshness: 'no_prices' }
    const out = draw(d)
    expect(out).not.toContain('intel-data-checks')
    expect(out).toContain('This stock is not covered.')
    expect(out).toContain('No 5-day score is on file for this stock in the last 30 trading days.')
    expect(out).toContain('no prices on file')
  })
  it('the not-covered words are the ones already used, once (the data check and the state do not repeat each other)', () => {
    const out = withStates({ ...base, coverage: 'not_covered' }, mc('not_covered'))
    expect(out.split('This stock is not covered.').length - 1).toBe(1)
  })
  it('the score sentence shows the stored number out of 100 and says it is not a chance of profit', () => {
    const out = renderToString(<ProfileStates states={base} score={0.74} latestBar="2026-11-25" />)
    expect(out).toContain('A 5-day score is on file: 74 out of 100 (a ranking number, not a chance of profit).')
    // no stored number to show: the sentence still says a score is on file, and invents no number
    expect(renderToString(<ProfileStates states={base} />)).not.toContain('out of 100')
  })
  it('owner: the no-score line is followed by the stored reason, and nothing is added when there is none', () => {
    const none = { ...base, score: 'unavailable' as const }
    const gap = { code: 'too_little_history', text: 'Not enough price history yet. The model needs about a year of daily prices for a stock.' }
    const out = renderToString(<ProfileStates states={none} scoreGap={gap} />).replace(/<!-- -->/g, '')
    expect(out).toContain('No 5-day score is on file for this stock in the last 30 trading days.')
    expect(out).toContain('data-testid="state-score-gap"')
    expect(out).toContain(gap.text)
    for (const g of [null, undefined]) expect(renderToString(<ProfileStates states={none} scoreGap={g} />)).not.toContain('state-score-gap')
  })
  it('a score on file never shows a reason, even if one is passed', () => {
    const out = renderToString(<ProfileStates states={base} score={0.6} scoreGap={{ code: 'unknown', text: 'x reason' }} />)
    expect(out).not.toContain('x reason')
  })
  it('a member profile never shows the reason (the panel passes none to a member)', () => {
    const d = detail('member', checks({ score_gap: { code: 'unknown', text: 'secret reason' } }))
    d.states = { ...base, score: 'unavailable' }
    expect(draw(d)).not.toContain('secret reason')
  })
  describe('a saved score that the 5-day research record does not hold', () => {
    const gap = { code: 'unknown', text: 'secret reason' }
    const withSaved = (audience: 'owner' | 'member', score: number | null, five: Record<string, unknown> = {}) => {
      const d = detail(audience, checks({ score_gap: gap }))
      d.states = { ...base, score: 'unavailable' }
      d.horizons = { '5': { horizon_days: 5, research_only: false, status: 'no_record', latest: null, latest_is_latest_session: false,
        record_history: [], score_history: [{ session_date: '2026-11-25', score }], outcomes: { research_records: [] }, truncated: false, ...five } } as unknown as StockIntelligenceDetail['horizons']
      return draw(d)
    }
    it('owner: the saved score is named, and no reason for a missing one is given', () => {
      const out = withSaved('owner', 0.64)
      expect(out).toContain('A saved 5-day score is on file from 25 Nov 2026: 64 out of 100')
      expect(out).not.toContain('No 5-day score is on file')
      expect(out).not.toContain(gap.text)
    })
    it('member: nothing false is said, and the saved score, its day and the reason are not shown', () => {
      const out = withSaved('member', 0.64)
      expect(out).not.toContain('No 5-day score is on file')
      expect(out).toContain('research record has no 5-day score.')
      for (const hidden of ['64', 'saved 5-day score', '25 Nov 2026', gap.text]) expect(out).not.toContain(hidden)
    })
    it('an entry without a number is not a score, for either reader', () => {
      for (const who of ['owner', 'member'] as const) expect(withSaved(who, null)).toContain('No 5-day score is on file for this stock in the last 30 trading days.')
    })
  })
  it('the fresh line shows the date of the latest price', () => {
    const d = detail('member')
    d.states = base
    expect(draw(d)).toContain('Prices are up to date (latest: 25 Nov).')
  })
})

describe('changed prices (V2-M01-T05 slice 2, owner only)', () => {
  const item = { day: '2026-11-20', corrected_at: '2026-11-21T08:30:00+05:30', old_close: 100, new_close: 101.5, close_change_pct: 0.015, old_volume: 10, new_volume: 12 }

  it('says which bar was changed, from what to what, and when it was recorded, plus the count', () => {
    const out = draw(detail('owner', checks({ corrections: { state: 'changed', count: 2, newest: item, items: [item] } })))
    expect(out).toContain('Price for 20 Nov was changed after we stored it: close 100.00 to 101.50 (+1.5%), recorded 21 Nov.')
    expect(out).toContain('2 changed bars on record in the last 20 sessions.')
  })

  it('names a volume-only change by its volume, never as a close change', () => {
    const v = { ...item, new_close: 100, close_change_pct: 0, old_volume: 1000, new_volume: 1200 }
    const out = draw(detail('owner', checks({ corrections: { state: 'changed', count: 1, newest: v, items: [v] } })))
    expect(out).toContain('volume 1,000 to 1,200')
    expect(out).toContain('1 changed bar on record')
  })

  it('none on record is worded "on record", never "none"', () => {
    const out = draw(detail('owner', checks({ corrections: { state: 'none_on_record', count: 0 } })))
    expect(out).toContain('No changed prices on record for the last 20 sessions.')
    expect(out).not.toMatch(/No changed prices\./)
  })

  it('a read that failed says "not available", and an older server says nothing', () => {
    expect(draw(detail('owner', checks({ corrections: null })))).toContain('Changed prices: Not available.')
    const old = draw(detail('owner', checks()))
    expect(old).not.toContain('corrections')
    expect(old).not.toContain('Changed prices')
  })

  it('a member profile never renders it, even if a field is passed', () => {
    const member = checks({ corrections: { state: 'changed', count: 1, newest: item, items: [item] } })
    const out = draw(detail('member', { ...member, audience: 'member' }))
    expect(out).not.toContain('changed after we stored it')
    expect(out).not.toContain('Changed prices')
  })

  it('has no verdict, colour or advice words', () => {
    const out = draw(detail('owner', checks({ corrections: { state: 'changed', count: 1, newest: item, items: [item] } })))
    const block = out.slice(out.indexOf('data-testid="corrections"'), out.indexOf('data-testid="elig"'))
    expect(block.toLowerCase()).not.toMatch(/recommend|should|\bgood\b|\bbad\b|verdict|safe|buy|sell/)
    expect(block).not.toMatch(/color:\s*(red|green)/)
  })
})
