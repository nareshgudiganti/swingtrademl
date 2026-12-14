// R05-T06 Brain history view: on the Why (AI) page a person can pick a past day and see that day's STORED answer for
// one stock, read from GET /brain/why/{symbol}?on=<day>. Today (no day in the address) keeps the live behaviour.
// Display only: no decision, rule or access check is changed. Everything here is fictional.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import type { BrainDecision, BrainRun, BrainWhy } from '../api/types'
import { todayIst } from './historyDay'
import AIDecision from './pages/AIDecision'
import { ACTIONABLE } from './recommendationFixtures'

const PAST = '2026-12-10'
const PAST_LABEL = 'Thu, 10 Dec 2026'

const decision = (over: Partial<BrainDecision> = {}): BrainDecision =>
  ({
    id: 7,
    run_id: 'night-10',
    symbol: 'INFY',
    kind: 'idea',
    recommendation: ACTIONABLE,
    word: 'WATCH',
    reasons: ['Stored reason from 10 Dec'],
    entry_low: null,
    entry_high: null,
    target: null,
    stop: null,
    qty: null,
    horizon_days: 15,
    confidence: 0.6,
    honest_score: null,
    evidence_text: null,
    downgraded_from: null,
    downgrade_reason: null,
    overruled_word: null,
    overruled_by: null,
    overrule_reason: null,
    overruled_at: null,
    ...over,
  }) as BrainDecision

/** Today's nightly run names INFY with a different word and reason, so a past answer can never be confused with it. */
const todayRun = {
  run_id: 'night-today', kind: 'nightly', as_of: '2026-12-14', live: true, ms: 1, error: null, counts: {}, status: 'done',
  started_at: '2026-12-14T10:20:00Z', banner: { mode: 'NORMAL', headline: null }, book: 'bot', modules: {},
  quality: { overall: null, stale: [] }, sectors: [], situations: [], portfolio: {},
  decisions: [decision({ id: 99, run_id: 'night-today', word: 'AVOID', reasons: ["Today's live reason"] })],
} as unknown as BrainRun

const storedTrace = [{ step: 'risk', module_id: 'M07', status: 'ok', ms: 1, reason: 'Stored risk step' }]

const stored = (over: Partial<BrainWhy> = {}): BrainWhy =>
  ({
    run_id: 'night-10',
    stored_for: PAST,
    answered_as_of: '2026-12-10T21:05:00+05:30',
    nightly: null,
    banner: { mode: 'NORMAL', headline: null },
    decision: decision(),
    trace: storedTrace,
    ...over,
  }) as BrainWhy

function page(path: string, opts: { owner?: boolean; answer?: BrainWhy; day?: string; symbol?: string; run?: BrainRun } = {}) {
  const c = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  c.setQueryData(['plan'], {
    can_manage_plans: !!opts.owner,
    unrestricted: !!opts.owner,
    features: ['trademind'],
    brain_enabled: true,
  })
  c.setQueryData(['brainLatest', 'nightly'], opts.run ?? todayRun)
  c.setQueryData(['brainHealth'], { enabled: true, stage: 'shadow', runs_today: 1 })
  c.setQueryData(['brainTrace', 'night-today'], { trace: [] })
  if (opts.answer) c.setQueryData(['brainWhyOn', opts.symbol ?? 'INFY', opts.day ?? PAST], opts.answer)
  const html = renderToString(
    <QueryClientProvider client={c}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/trademind/ai" element={<AIDecision />} />
          <Route path="/trademind/ai/:symbol" element={<AIDecision />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { html, text: visible(html), client: c }
}

const visible = (html: string) =>
  html
    .replace(/<!-- -->/g, '')
    .replace(/<[^>]+>/g, ' ')
    .replace(/&#x27;|&apos;/g, "'")
    .replace(/&amp;/g, '&')
    .replace(/\s+/g, ' ')

const dateInput = (html: string) => /<input[^>]*type="date"[^>]*>/.exec(html)?.[0] ?? ''

describe('R05-T06: a past day shows that day\'s stored answer', () => {
  it('names the day, shows the stored word and reasons, and not today\'s', () => {
    const { text } = page(`/trademind/ai/INFY?on=${PAST}`, { answer: stored() })
    expect(text).toContain(`Stored answer for ${PAST_LABEL}`)
    expect(text).toContain('not today')
    expect(text).toContain('Stored reason from 10 Dec')
    expect(text).toMatch(/recommended\s+WATCH for INFY/)
    expect(text).not.toContain("Today's live reason")
    expect(text).not.toContain('AVOID')
  })

  it('never calls the stored answer "as of now", and does not compare it with yesterday', () => {
    const { text } = page(`/trademind/ai/INFY?on=${PAST}`, { answer: stored() })
    expect(text).not.toContain('Answer as of now')
    expect(text).not.toContain('What changed since yesterday')
  })

  it('the date box shows the chosen day, cannot go past today, and offers the way back', () => {
    const { html, text } = page(`/trademind/ai/INFY?on=${PAST}`, { answer: stored() })
    const input = dateInput(html)
    expect(input).toContain(`value="${PAST}"`)
    expect(input).toContain(`max="${todayIst()}"`)
    expect(text).toContain('Back to today')
  })

  it('does not start a live brain run or read today\'s trace for a past day', () => {
    // TCS is not in today's run, so today it would ask the brain for a fresh live answer (['brainWhy', 'TCS']).
    const answer = stored({ decision: decision({ symbol: 'TCS' }) })
    const { client, text } = page(`/trademind/ai/TCS?on=${PAST}`, { owner: true, answer, symbol: 'TCS' })
    expect(text).toContain('Stored reason from 10 Dec')
    const keys = client.getQueryCache().getAll().map((q) => JSON.stringify(q.queryKey))
    expect(keys).not.toContain(JSON.stringify(['brainWhy', 'TCS']))
    expect(keys).toContain(JSON.stringify(['brainWhyOn', 'TCS', PAST]))
  })

  it('today, the same stock not in today\'s run asks for the live answer as before', () => {
    const { client } = page('/trademind/ai/TCS', { symbol: 'TCS' })
    const keys = client.getQueryCache().getAll().map((q) => JSON.stringify(q.queryKey))
    expect(keys).toContain(JSON.stringify(['brainWhy', 'TCS']))
  })
})

describe('R05-T06: a day with no stored answer says so plainly', () => {
  it('no stored run that day', () => {
    const answer = stored({ run_id: null as unknown as string, decision: null, trace: [], note: `There is no stored brain run for ${PAST}.` })
    const { text } = page(`/trademind/ai/INFY?on=${PAST}`, { answer })
    expect(text).toContain(`No stored answer for INFY on ${PAST_LABEL}`)
    expect(text).toContain(`There is no stored brain run for ${PAST}.`)
    expect(text).toContain('Back to today')
    expect(text).not.toContain("Today's live reason")
  })

  it('a run that day that did not name the stock', () => {
    const answer = stored({ decision: null, trace: [], note: "The brain's run that day did not name this stock." })
    const { text } = page(`/trademind/ai/INFY?on=${PAST}`, { answer })
    expect(text).toContain(`No stored answer for INFY on ${PAST_LABEL}`)
    expect(text).toContain("The brain's run that day did not name this stock.")
  })
})

describe('R05-T06: today keeps the live behaviour', () => {
  it('with no day in the address: today\'s answer, no stored-answer wording, date box on today', () => {
    const { html, text } = page('/trademind/ai/INFY')
    expect(text).toContain("Today's live reason")
    expect(text).toMatch(/recommends\s+AVOID for INFY/)
    expect(text).not.toContain('Stored answer for')
    expect(text).not.toContain('Back to today')
    expect(dateInput(html)).toContain(`value="${todayIst()}"`)
  })

  it('today or a future day in the address is today\'s live answer, never a stored read', () => {
    for (const day of [todayIst(), '2999-01-01', 'not-a-day']) {
      const { text, client } = page(`/trademind/ai/INFY?on=${day}`)
      expect(text).toContain("Today's live reason")
      expect(text).not.toContain('Stored answer for')
      // A switched-off query still sits in the cache under an empty key; a stored read would carry the stock and day.
      const asked = client.getQueryCache().getAll().filter((q) => q.queryKey[0] === 'brainWhyOn' && q.queryKey[1] != null)
      expect(asked).toEqual([])
    }
  })
})

describe('R05-T06: access rules are unchanged', () => {
  it('a member sees the stored answer but not the step-by-step trace', () => {
    const { text } = page(`/trademind/ai/INFY?on=${PAST}`, { answer: stored({ trace: [] }) })
    expect(text).toContain('Stored reason from 10 Dec')
    expect(text).not.toContain('How the brain worked through this run')
  })

  it('the owner sees the stored run\'s own trace', () => {
    const { text } = page(`/trademind/ai/INFY?on=${PAST}`, { owner: true, answer: stored() })
    expect(text).toContain('How the brain worked through this run')
    expect(text).toContain('Stored risk step')
  })
})

describe('R05-T06 review follow-ups', () => {
  it('an answer the server did not mark as stored is never called a stored answer (a computer clock a day fast)', () => {
    // The server treats the day as its today and answers live: no stored_for.
    const live = stored({ stored_for: undefined, answered_as_of: '2026-12-10T14:32:00+05:30' })
    const { text } = page(`/trademind/ai/INFY?on=${PAST}`, { answer: live })
    expect(text).not.toContain('Stored answer for')
    expect(text).not.toContain('recommended WATCH')
    expect(text).toContain('Stored reason from 10 Dec')
    expect(text).toContain('Back to today')
  })

  it('a past day with no stock named and no ideas today shows the plain "No ideas yet" card', () => {
    const empty = { ...todayRun, decisions: [] } as unknown as BrainRun
    const { text } = page(`/trademind/ai?on=${PAST}`, { run: empty })
    expect(text).toContain('No ideas yet')
    expect(text).not.toContain('No stored answer for')
  })
})
