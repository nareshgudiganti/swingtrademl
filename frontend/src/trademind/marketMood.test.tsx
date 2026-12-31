// V3-D-03: one wording for the market mood on every screen: the last nightly Brain decision, with its real time,
// never the live market, and with a newer stricter daytime check beside it.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import type { BrainRun } from '../api/types'
import { marketSentence } from './briefSentences'
import { MarketMoodLine, dateTimeIst, moodSentence } from './marketMood'
import Market from './pages/Market'
import MarketNew from './pages/MarketNew'
import Today from './pages/Today'
import { todayHeadline } from './today/answerRules'

// Stored at 3:52 pm, made for 3:50 pm: the screens show the time of the decision.
const run = {
  run_id: 'r1', kind: 'nightly', as_of: '2026-12-09T10:20:00Z', live: true, ms: 1, error: null, counts: {}, status: 'done',
  started_at: '2026-12-09T10:22:00Z', banner: { mode: 'DEFENSIVE', headline: 'NIFTY fell 3% today.' }, book: 'paper',
  modules: {}, quality: { overall: null, stale: [] }, sectors: [], situations: [], portfolio: {}, decisions: [],
} as unknown as BrainRun
const WHEN = '9 Dec 2026, 3:50 pm IST'
const WARNING = 'A newer Brain check (10 Dec 2026, 1:45 pm IST) was stricter: new buys are paused. The Brain said then: “The market fell sharply.”'
const warned = {
  ...run,
  stricter_daytime_check: { run_id: 'r2', run_at: '2026-12-10T13:45+05:30', mode: 'NO_NEW_TRADES', reason: 'The market fell sharply.' },
} as unknown as BrainRun

const text = (html: string) => html.replace(/<!-- -->/g, '').replace(/<[^>]+>/g, ' ').replace(/&#x27;/g, "'").replace(/\s+/g, ' ')
const count = (s: string, part: string) => s.split(part).length - 1

const SCREENS = {
  'Portfolio and Reports line': (r: BrainRun) => <MarketMoodLine run={r} loaded />,
  'Today, new look': () => <Today answerFirst />,
  'Today, classic look': () => <Today />,
  'Market, new look': () => <MarketNew />,
  'Market, classic look': () => <Market />,
}

function render(name: keyof typeof SCREENS, r: BrainRun): string {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['brainLatest', 'nightly'], r)
  client.setQueryData(['plan'], { unrestricted: false, can_manage_plans: false, can_see_real_account: false, features: ['trademind'] })
  return text(
    renderToString(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/trademind']}>{SCREENS[name](r)}</MemoryRouter>
      </QueryClientProvider>,
    ),
  )
}

describe.each(Object.keys(SCREENS) as (keyof typeof SCREENS)[])('%s', (name) => {
  it('says it is the last nightly Brain decision, with its real time, and not the live market', () => {
    const t = render(name, run)
    expect(t).toContain('last nightly Brain decision')
    expect(t).toContain(WHEN)
    expect(t).not.toContain('3:52')
    expect(t).toContain('This is not the live market.')
    expect(t).toContain('The Brain said then: “NIFTY fell 3% today.”')
    expect(t).not.toMatch(/Market today|Careful market: no new trades today|· now|market looks tonight/)
    expect(t).not.toContain('A newer Brain check')
  })
  it('shows a newer, stricter daytime check once', () => {
    expect(count(render(name, warned), WARNING)).toBe(1)
  })
})

// Every line of a page that speaks of the market must be about that decision, also when the run is old.
const CURRENT_WORDS = /today's market|situation today|no new buys today/i
const situation = { scope: 'market', subject: 'market', label: 'steady uptrend', is_unknown: false, evidence: [] }

describe.each(Object.keys(SCREENS) as (keyof typeof SCREENS)[])('%s: no other line calls that mood today', (name) => {
  it.each([
    ['a named situation', { situations: [situation] }],
    ['no named situation', { situations: [] }],
    ['a night with new buys paused and no ideas', { banner: { mode: 'NO_NEW_TRADES', headline: null } }],
  ])('%s', (_what, change) => {
    expect(render(name, { ...run, ...change } as unknown as BrainRun)).not.toMatch(CURRENT_WORDS)
  })
})

it('the named situation and the pause are told as part of that decision', () => {
  const named = { ...run, situations: [situation] } as unknown as BrainRun
  expect(render('Market, new look', named)).toContain('The Brain named that market: steady uptrend.')
  expect(render('Market, classic look', run)).toContain('The Brain did not recognise a named market situation in that run.')
  const paused = { ...run, banner: { mode: 'NO_NEW_TRADES', headline: null } } as unknown as BrainRun
  expect(render('Today, classic look', paused)).toContain('No TRADE or WATCH idea in the latest run — new buys were paused at that decision.')
})

it("on the new Today the newer warning comes straight after the night's mood, before the older reason", () => {
  const t = render('Today, new look', warned)
  expect(t.indexOf('A newer Brain check')).toBeLessThan(t.indexOf('The Brain said then: “NIFTY fell 3% today.”'))
})

describe('the shared words', () => {
  it('a time is India time; a day without a time stays a day', () => {
    expect(dateTimeIst('2026-12-09T19:00:00Z')).toBe('10 Dec 2026, 12:30 am IST')
    expect(dateTimeIst('2026-12-09')).toBe('9 Dec 2026')
    expect(dateTimeIst(null)).toBe('time not available')
    expect(dateTimeIst('not a date')).toBe('time not available')
  })
  it('a missing mood is said, never guessed', () => {
    expect(moodSentence({ mode: null, at: run.as_of, reason: null })).toBe(`Market mood at the last nightly Brain decision (${WHEN}): not recorded.`)
    expect(text(renderToString(<MarketMoodLine run={undefined} loaded />))).toContain('Market mood: not available.')
    expect(text(renderToString(<MarketMoodLine run={undefined} loaded={false} />))).toContain('Market mood: loading.')
  })
  it('a warning is kept when the night itself has no mood', () => {
    const t = text(renderToString(<MarketMoodLine run={{ ...warned, banner: { mode: null, headline: null } }} loaded />))
    expect(t).toContain('not recorded')
    expect(t).toContain(WARNING)
  })
  it("Today's headline and the daily brief name the night and its time", () => {
    const none = { TRADE: 0, WATCH: 0, WAIT: 0, AVOID: 0 }
    expect(todayHeadline('NO_NEW_TRADES', none, 0, run.as_of)).toBe(`No new trades: new buys were paused at the last nightly Brain decision (${WHEN}).`)
    expect(todayHeadline('DEFENSIVE', none, 0, run.as_of)).toBe(`No new trades: the market mood was careful at the last nightly Brain decision (${WHEN}).`)
    expect(marketSentence({ mode: 'DEFENSIVE', reason: null, at: run.as_of })).toBe(`Market mood at the last nightly Brain decision (${WHEN}): careful. This is not the live market.`)
  })
})
