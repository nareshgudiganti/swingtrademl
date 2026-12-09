// Say why there are no tradeable ideas: when the brain found ideas worth trading but safety limits blocked every one,
// Today (both looks) and Opportunities say so in one plain line with the counts and the most common reason.
// Display only: built from the run's own decisions, no decision or limit changes.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import type { BrainDecision, BrainRun } from '../api/types'
import { blockedByLimits, blockedByLimitsLine } from './emptyReasons'
import Opportunities from './pages/Opportunities'
import Today from './pages/Today'
import { ACTIONABLE } from './recommendationFixtures'

let nextId = 1
const dec = (symbol: string, word: string, over: Partial<BrainDecision> = {}): BrainDecision =>
  ({
    id: nextId++, run_id: 'r1', symbol, kind: 'idea', recommendation: ACTIONABLE, word, reasons: [`${symbol} reason`],
    entry_low: 100, entry_high: 102, target: 108, stop: 96, qty: 0, horizon_days: 15, confidence: 0.6,
    honest_score: null, evidence_text: null, downgraded_from: null, downgrade_reason: null, overruled_word: null,
    overrule_reason: null, overruled_by: null, overruled_at: null, ...over,
  }) as BrainDecision

const STRESS = 'Good idea, but the risk check said no: The market looks under stress right now.'
const SIZE = 'Good idea, but the risk check said no: The order would be smaller than the minimum position.'
const blocked = (symbol: string, reason = STRESS) =>
  dec(symbol, 'WATCH', { downgraded_from: 'TRADE', downgrade_reason: reason, reasons: [reason] }) // like the brain: first reason = the downgrade

const base = {
  run_id: 'r1', kind: 'nightly', as_of: '2026-12-08', live: true, ms: 1, error: null, counts: {}, status: 'done',
  started_at: '2026-12-08T13:20:00Z', banner: { mode: 'DEFENSIVE', headline: 'Careful.' }, book: 'bot', modules: {},
  quality: { overall: null, stale: [] }, sectors: [], situations: [], portfolio: {},
}
const runOf = (decisions: BrainDecision[]) => ({ ...base, decisions }) as unknown as BrainRun

const allBlocked = runOf([
  blocked('AAA'), blocked('BBB'), blocked('CCC', SIZE), dec('DDD', 'WAIT'), dec('EEE', 'AVOID'),
])
const someTradeable = runOf([dec('AAA', 'TRADE', { qty: 10 }), blocked('BBB'), blocked('CCC')])
const nothingBlocked = runOf([dec('AAA', 'WATCH'), dec('BBB', 'WAIT'), dec('CCC', 'AVOID')])

function render(run: BrainRun | null, page: 'classic' | 'new' | 'opportunities'): string {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  if (run) client.setQueryData(['brainLatest', 'nightly'], run)
  client.setQueryData(['plan'], { unrestricted: false, can_manage_plans: false, can_see_real_account: false, features: ['trademind'] })
  return renderToString(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[page === 'opportunities' ? '/trademind/opportunities' : '/trademind']}>
        {page === 'opportunities' ? <Opportunities /> : <Today answerFirst={page === 'new'} />}
      </MemoryRouter>
    </QueryClientProvider>,
  )
}
const text = (html: string) =>
  html.replace(/<!-- -->/g, '').replace(/<[^>]+>/g, ' ').replace(/&#x27;|&apos;/g, "'").replace(/\s+/g, ' ')

const LINE =
  'The brain found 3 ideas worth trading today, but all 3 were blocked by safety limits. No new trades. ' +
  'Most common reason (2 of 3): The market looks under stress right now.'

describe('the line itself', () => {
  it('counts the blocked ideas and names the most common reason', () => {
    expect(blockedByLimits(allBlocked.decisions)).toEqual({
      total: 3, reason: 'The market looks under stress right now', reasonCount: 2,
    })
    expect(blockedByLimitsLine(allBlocked.decisions, 0)).toBe(LINE)
  })
  it('says "it was" for one idea', () => {
    expect(blockedByLimitsLine([blocked('AAA')], 0)).toMatch(/^The brain found 1 idea worth trading today, but it was blocked/)
  })
  it('is silent when a tradeable idea stands, when nothing was blocked, and for an owner overrule', () => {
    expect(blockedByLimitsLine(someTradeable.decisions, 1)).toBeNull()
    expect(blockedByLimitsLine(nothingBlocked.decisions, 0)).toBeNull()
    expect(blockedByLimitsLine([{ ...blocked('AAA'), overruled_word: 'AVOID' } as BrainDecision], 0)).toBeNull()
    expect(blockedByLimitsLine([dec('AAA', 'WATCH', { downgraded_from: 'TRADE', downgrade_reason: 'Results are due in 3 days.' })], 0)).toBeNull()
  })
})

describe.each([
  ['Today, classic look', 'classic'],
  ['Today, new look', 'new'],
  ['Opportunities', 'opportunities'],
] as const)('%s', (_name, page) => {
  it('all ideas blocked: shows the one line with the counts and the reason', () => {
    const html = render(allBlocked, page)
    expect(html).toContain('data-testid="blocked-by-limits"')
    expect(text(html)).toContain(LINE)
  })
  it('all ideas blocked: the generic "none passed the checks" note is hidden', () => {
    const t = text(render(allBlocked, page))
    expect(t).not.toMatch(/none of the stocks passed|no stock passed|passed the brain's checks/)
    expect(render(allBlocked, page)).not.toContain('data-testid="no-trade-reason"')
  })
  it('some tradeable: no line', () => {
    expect(render(someTradeable, page)).not.toContain('blocked-by-limits')
  })
  it('nothing blocked: no line, and the generic note stays exactly as before', () => {
    const html = render(nothingBlocked, page)
    expect(html).not.toContain('blocked-by-limits')
    expect(text(html)).toMatch(/Careful" mode|no stock passed its checks/)
  })
})

describe('no run yet', () => {
  it.each(['classic', 'new', 'opportunities'] as const)('%s keeps its existing empty state and shows no line', (page) => {
    const html = render(null, page)
    expect(html).not.toContain('blocked-by-limits')
  })
})

describe('counted by the server\'s why_not kind, not by matching text', () => {
  const item = (kind: string) => ({ kind, text: 'x', detail: null })
  it('an idea whose why_not says risk_no_room is blocked even if its stored text is worded differently', () => {
    const d = dec('ZZZ', 'WATCH', {
      downgraded_from: 'TRADE',
      downgrade_reason: 'Held back by a safety limit.',
      why_not: [item('risk_no_room')],
    } as Partial<BrainDecision>)
    expect(blockedByLimits([d])).toMatchObject({ total: 1 })
  })
  it('an idea whose why_not says something else is not counted, even if its text mentions the risk check', () => {
    const d = dec('ZZZ', 'WATCH', {
      downgraded_from: 'TRADE',
      downgrade_reason: STRESS,
      why_not: [item('below_buy_level')],
    } as Partial<BrainDecision>)
    expect(blockedByLimits([d])).toBeNull()
  })
})

describe('a member never gets the blocked-by-safety-limits line', () => {
  // The decision exactly as the API sends it to a member: the risk check's own words are replaced by one number-free
  // line, and the server's `why_not` says `risk_not_approved` (never `risk_no_room`).
  const PUBLIC = 'The risk gate did not approve this trade.'
  const asMember = (symbol: string) =>
    dec(symbol, 'WATCH', {
      downgraded_from: 'TRADE',
      downgrade_reason: PUBLIC,
      reasons: [PUBLIC],
      why_not: [{ kind: 'risk_not_approved', text: 'The brain did not approve a new buy today.', detail: null }],
    } as Partial<BrainDecision>)
  const memberRun = runOf([asMember('AAA'), asMember('BBB'), asMember('CCC'), dec('DDD', 'WAIT')])

  it('counts nothing, so no line', () => {
    expect(blockedByLimits(memberRun.decisions)).toBeNull()
    expect(blockedByLimitsLine(memberRun.decisions, 0)).toBeNull()
  })
  it('the same holds with an older server (no why_not): the number-free line is not a risk-check line', () => {
    const old = memberRun.decisions.map((d) => ({ ...d, why_not: undefined }) as BrainDecision)
    expect(blockedByLimitsLine(old, 0)).toBeNull()
  })
  it.each(['classic', 'new', 'opportunities'] as const)('%s shows no blocked line for a member-shaped run', (page) => {
    expect(render(memberRun, page)).not.toContain('blocked-by-limits')
  })
})
