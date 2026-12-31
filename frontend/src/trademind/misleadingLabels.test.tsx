// V3-UX-01 display fixes: a label must never say something the screen does not show. Real shares are not "practice
// money", the test trades are not "the bot's book", old Admin figures are not "live", a score is not a chance, and
// an idea keeps its WATCH / WAIT / AVOID word beside "Research only". Fictional symbols and figures.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { BrainDecision, WatchTrackerItem } from '../api/types'
import PlanHome from '../pages/PlanHome'
import { bookOf, moneyLabel } from './books'
import { IdeasTable } from './IdeasTable'
import AdminHome from './pages/AdminHome'
import { RESEARCH_ONLY } from './recommendation'
import { ACTIONABLE, EXPERIMENT } from './recommendationFixtures'
import TradeMindApp from './TradeMindApp'
import GrowwTracker from './pages/GrowwTracker'
import { entryNote } from './trackerRules'

const text = (html: string) => html.replace(/<!-- -->/g, '').replace(/<[^>]+>/g, ' ').replace(/&#x27;/g, "'").replace(/\s+/g, ' ')

beforeEach(() => {
  vi.stubEnv('VITE_CLASSIC_LOOK', 'off') // draw the New look, as in the live app
  const store = new Map<string, string>()
  vi.stubGlobal('localStorage', {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => void store.set(k, v),
    removeItem: (k: string) => void store.delete(k),
    clear: () => store.clear(),
  })
})

type Role = 'owner' | 'tester' | 'member'
const newClient = () => new QueryClient({ defaultOptions: { queries: { retry: false } } })
const wrap = (client: QueryClient, node: React.ReactNode, path = '/trademind') =>
  renderToString(<QueryClientProvider client={client}><MemoryRouter initialEntries={[path]}>{node}</MemoryRouter></QueryClientProvider>)

function app(path: string, role: Role, status?: Record<string, unknown>, tracker?: Record<string, unknown>): string {
  const client = newClient()
  const owner = role === 'owner'
  client.setQueryData(['me'], { id: 1, username: 'u', role, is_superuser: owner })
  client.setQueryData(['brainStage'], { stage: 'shadow', plain: 'Practice stage' })
  client.setQueryData(['plan'], { can_see_real_account: owner, unrestricted: role !== 'member', features: ['trademind'] })
  if (status) client.setQueryData(['status'], status)
  if (tracker) client.setQueryData(['myWatchlistTracker'], tracker)
  return wrap(client, <TradeMindApp ownerConsole={owner} />, path)
}
const strip = (html: string) => text(/data-testid="book-strip"[\s\S]*?<\/div>/.exec(html)?.[0] ?? '')
const badge = (html: string) => /<span class="tmn-practice[^>]*>[^<]*/.exec(html)?.[0] ?? ''

describe('the money badge in the menu', () => {
  // The server sends the `groww` key only to the Groww account owner; `last_success_at` says it has been read.
  const FOLLOWED = { as_of: null, horizon_days: 15, items: [] }
  const SYNCED = { ...FOLLOWED, groww: { configured: true, last_success_at: '2026-12-04T10:05:00Z', last_status: 'complete', last_attempt_at: null } }
  const NEVER_READ = { ...FOLLOWED, groww: { configured: false, last_success_at: null, last_status: null, last_attempt_at: null } }

  it('says real money on My Zerodha, and real shares on the tracker of a connected Groww account', () => {
    expect(moneyLabel('/trademind/holdings')).toMatchObject({ real: true, text: 'Real money' })
    expect(moneyLabel('/trademind/groww-tracker', true)).toMatchObject({ real: true, text: 'Your real Groww shares' })
    expect(moneyLabel('/trademind/opportunities', true).real).toBe(false)
    for (const p of ['/trademind/holdings', '/trademind/groww-tracker']) {
      const html = app(p, 'owner', undefined, SYNCED)
      expect(html).not.toContain('data-testid="stage-chip"')
      const b = badge(html)
      expect(b).toContain('tmn-practice-real')
      expect(b).not.toMatch(/paper/i)
    }
  })
  it.each(['owner', 'tester', 'member'] as const)('a %s without a connected Groww account follows stocks: never "real", never "practice"', (role) => {
    for (const tracker of [FOLLOWED, undefined]) {
      const html = app('/trademind/groww-tracker', role, undefined, tracker)
      expect(badge(html)).toContain('Stocks you follow')
      expect(badge(html)).not.toContain('tmn-practice-real')
      expect(text(html)).not.toMatch(/real Groww shares|Stocks you bought in Groww|paper trading only/i)
    }
    expect(text(app('/trademind/groww-tracker', role, undefined, FOLLOWED))).toContain('Nothing here places an order.')
  })
  it('a Groww account that was never read holds no "real shares" yet', () => {
    const b = badge(app('/trademind/groww-tracker', 'owner', undefined, NEVER_READ))
    expect(b).toContain('Stocks you follow')
    expect(b).not.toContain('tmn-practice-real')
  })
  it('Trading History with the owner\'s own Zerodha trades is not called practice', () => {
    const b = badge(app('/trademind/records', 'owner'))
    expect(b).toContain('Practice and real money')
    expect(b).not.toContain('Everything here is paper')
    for (const role of ['tester', 'member'] as const) expect(badge(app('/trademind/records', role))).toContain('Practice · paper money')
  })
  it('upper case in the address does not turn real money into practice', () => {
    expect(moneyLabel('/trademind/HOLDINGS').text).toBe('Real money')
    expect(moneyLabel('/trademind/GROWW-TRACKER', true).real).toBe(true)
    expect(bookOf('/trademind/Holdings')?.kind).toBe('real')
  })
  it('still says practice money everywhere else', () => {
    for (const p of ['/trademind', '/trademind/portfolio', '/trademind/opportunities']) {
      expect(moneyLabel(p).real).toBe(false)
      const html = app(p, 'owner')
      expect(html).toContain('data-testid="stage-chip"')
      expect(badge(html)).toContain('Practice · paper money')
    }
  })
})

describe('Portfolio in the new look: whose trades are these', () => {
  it('the owner and a tester see the test trades, and the strip says so', () => {
    for (const role of ['owner', 'tester'] as const) {
      const html = app('/trademind/portfolio', role)
      expect(strip(html)).toContain('Testing (Paper)')
      expect(strip(html)).not.toContain('Paper Overview')
    }
  })
  it('a member still sees the bot book and its note', () => {
    expect(strip(app('/trademind/portfolio', 'member'))).toContain('Paper Overview')
  })
  it('with testing off the owner sees the bot book and its note', () => {
    expect(strip(app('/trademind/portfolio', 'owner', { paper_tester_enabled: false, trading_mode: 'paper' }))).toContain('Paper Overview')
  })
  it('with testing off a tester is told so, instead of a bot book the server refuses', () => {
    const html = app('/trademind/portfolio', 'tester', { paper_tester_enabled: false, trading_mode: 'paper' })
    expect(text(html)).toContain('Testing is switched off')
    expect(html).not.toContain('data-page="portfolio-new"')
    expect(strip(html)).not.toContain('Paper Overview')
  })
  it('the warning about a server that is not in paper mode stays', () => {
    expect(app('/trademind/portfolio', 'owner', { paper_tester_enabled: true, trading_mode: 'live' })).toContain('not in paper mode')
  })
  it('only the Portfolio page changes its note', () => {
    expect(bookOf('/trademind/positions', true)?.name).toBe('Bot (Paper)')
    expect(bookOf('/trademind/holdings', true)?.kind).toBe('real')
    expect(bookOf('/trademind', true)).toBeUndefined()
  })
})

describe('Groww Tracker texts', () => {
  const empty = { as_of: null, horizon_days: 15, items: [] }
  it('an empty list does not promise a Refresh button or automatic Groww trades', () => {
    const t = text(app('/trademind/groww-tracker', 'member', undefined, empty))
    expect(t).toContain('You are not following any stock yet.')
    expect(t).toContain('Save to my watchlist')
    expect(t).not.toMatch(/Press Refresh|buy or sell in Groww shows/)
  })
  it('the Groww owner is told when the numbers on screen could not be refreshed', () => {
    const client = newClient()
    client.setQueryData(['myWatchlistTracker'], { ...empty, groww: { configured: true, last_success_at: '2026-12-04T10:05:00Z' } })
    const page = () => wrap(client, <GrowwTracker />, '/trademind/groww-tracker')
    expect(page()).not.toContain('data-testid="stale-notice"')
    client.getQueryCache().find({ queryKey: ['myWatchlistTracker'] })!.setState({ status: 'error', error: new Error('no answer') })
    expect(page()).toContain('data-testid="stale-notice"')
  })
  it('a price the person typed in is not called a Groww price', () => {
    const k = { entry_source: 'your_price', source: 'manual' } as WatchTrackerItem
    expect(entryNote(k)).toBe('Price you typed in')
    expect(entryNote({ ...k, source: 'groww' })).toBe('Your Groww price')
    expect(entryNote({ ...k, entry_source: 'added_close' })).toBe('Close on the day you added it')
  })
})

describe('ideas table', () => {
  const dec = (word: string, over: Partial<BrainDecision> = {}) =>
    ({ id: 7, run_id: 'r', symbol: 'ZZTEST', kind: 'idea', recommendation: EXPERIMENT, word, reasons: ['r'], entry_low: null, entry_high: null,
      target: null, stop: null, qty: 0, horizon_days: 15, confidence: 0.6, honest_score: null, evidence_text: null, downgraded_from: null,
      downgrade_reason: null, overruled_word: null, overrule_reason: null, overruled_by: null, overruled_at: null, ...over }) as BrainDecision
  const cell = (d: BrainDecision) => {
    const html = wrap(newClient(), <IdeasTable rows={[d]} sorter={{ key: null, dir: 'desc', toggle: () => {} } as never} rankOf={() => 1} tierOf={() => undefined} />)
    return text(html.slice(html.indexOf('<tbody')).split('<td')[3] ?? '')
  }
  it.each(['WATCH', 'WAIT', 'AVOID'])('an unapproved %s keeps its word beside "Research only"', (word) => {
    expect(cell(dec(word))).toMatch(new RegExp(word, 'i'))
    expect(cell(dec(word))).toContain(RESEARCH_ONLY)
  })
  it('an unapproved TRADE shows only "Research only", never TRADE or BUY', () => {
    expect(cell(dec('TRADE'))).toContain(RESEARCH_ONLY)
    expect(cell(dec('TRADE'))).not.toMatch(/\b(trade|buy)\b/i)
  })
  it('an owner overrule to TRADE is still not shown as a buy', () => {
    expect(cell(dec('WATCH', { overruled_word: 'TRADE' }))).not.toMatch(/\b(trade|buy)\b/i)
  })
  it('an approved idea has no research label', () => {
    expect(cell(dec('WATCH', { recommendation: ACTIONABLE }))).not.toContain(RESEARCH_ONLY)
  })
})

describe('Admin when the server stops answering', () => {
  const SAFETY = { new_entries_enabled: true, exits_enabled: true, halted_by: null, halt_reason: null }
  const STATUS = { trading_mode: 'paper', live_trading_enabled: false, broker_authenticated: true, scheduler_running: true, paper_tester_enabled: true }
  function admin(failed: string[]): string {
    const client = newClient()
    const at = Date.parse('2026-10-16T19:00:00+05:30')
    client.setQueryData(['plan'], { can_see_real_account: false, unrestricted: true, features: [] })
    client.setQueryData(['safetyState'], SAFETY, { updatedAt: at })
    client.setQueryData(['status'], STATUS, { updatedAt: at })
    for (const k of failed) client.getQueryCache().find({ queryKey: [k] })!.setState({ status: 'error', error: new Error('down') })
    return wrap(client, <AdminHome />)
  }
  const tone = (html: string, id: string) => new RegExp(`data-row="${id}"[\\s\\S]*?tmw3-badge-(\\w+)`).exec(html)?.[1]

  it('says when the values were read, and no old value stays green', () => {
    const html = admin(['safetyState', 'status'])
    expect(html).toContain('data-testid="stale-notice"')
    expect(text(html)).toMatch(/Not live: read at .*19:00/)
    expect(text(html)).not.toContain('Live state')
    for (const id of ['entries', 'exits', 'tester', 'zerodha', 'mode']) expect(tone(html, id)).toBe('grey')
  })
  it('greys only the part that could not be read', () => {
    const html = admin(['status'])
    expect(tone(html, 'zerodha')).toBe('grey')
    expect(tone(html, 'entries')).toBe('green')
  })
  it('is unchanged while everything answers', () => {
    const html = admin([])
    expect(html).not.toContain('stale-notice')
    expect(text(html)).toContain('Live state')
    expect(tone(html, 'entries')).toBe('green')
  })
})

describe('plan home: what the score is', () => {
  it('calls it a score used for ranking, never a chance', () => {
    const t = text(wrap(newClient(), <PlanHome />, '/home'))
    expect(t).toContain('How these picks are made')
    expect(t).not.toMatch(/how likely|that chance/i)
    expect(t).toContain('It is not a chance of making a profit')
  })
})
