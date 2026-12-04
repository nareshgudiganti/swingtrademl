import { describe, expect, it } from 'vitest'

import type { WatchTrackerItem } from '../api/types'
import {
  RECONCILE_LABEL,
  fillsText,
  totalsNote,
  SYNC_BADGE,
  fmtSyncStamp,
  syncState,
  actionText,
  barPosition,
  buyDateKnown,
  buildPatch,
  deltaView,
  filterItems,
  fmtBoughtOn,
  fmtMoney,
  fmtPct,
  fmtPrice,
  fmtRupees,
  formFromItem,
  needsActionCount,
  parseBuyPrice,
  parseQuantity,
  todayIst,
  pips,
  scoreText,
  sortItems,
  stopTarget,
  whatToDo,
  todayActions,
} from './trackerRules'

const item = (symbol: string, state: WatchTrackerItem['state'], over: Partial<WatchTrackerItem> = {}): WatchTrackerItem => ({
  symbol, name: null, added_at: '2026-11-01T00:00:00Z', note: null, buy_price: null, bought_on: '2026-11-02', quantity: null,
  invested: null, profit_amount: null, entry_price: 100, entry_source: 'added_close',
  last_price: 103, return_pct: 3, today_pct: 0.5, days_done: 4, score_today: 80, score_prev: 78, score_delta: 2, score_first: 75,
  scores: [], closes: [], state, ...over,
})

describe('tracker rules', () => {
  it('formats numbers and never shows NaN', () => {
    expect(fmtPct(3.24)).toBe('+3.2%')
    expect(fmtPct(-1)).toBe('−1.0%')
    expect(fmtPct(-0.001, 1)).toBe('0.0%')
    expect(fmtPct(null)).toBe('—')
    expect(fmtPct(Number.NaN)).toBe('—')
    expect(fmtPrice(4210)).toBe('₹4,210')
    expect(fmtPrice(182.4)).toBe('₹182.4')
    expect(fmtPrice(null)).toBe('—')
    expect(scoreText(null)).toBe('—')
    expect(scoreText(84.4)).toBe('84')
  })

  it('stop and target prices only when the entry is known', () => {
    expect(stopTarget(1000)).toEqual({ stop: 960, target: 1080 })
    expect(stopTarget(null)).toBeNull()
    expect(stopTarget(0)).toBeNull()
  })

  it('bar position is clamped between -6% and +10%', () => {
    expect(barPosition(-6)).toBe(0)
    expect(barPosition(-50)).toBe(0)
    expect(barPosition(10)).toBe(100)
    expect(barPosition(99)).toBe(100)
    expect(barPosition(2)).toBe(50)
    expect(barPosition(null)).toBeNull()
  })

  it('score change shows an arrow and the size', () => {
    expect(deltaView(3)).toEqual({ arrow: '▲', text: '3', tone: 'pos' })
    expect(deltaView(-2.4)).toEqual({ arrow: '▼', text: '2', tone: 'neg' })
    expect(deltaView(0).arrow).toBe('–')
    expect(deltaView(null).text).toBe('—')
  })

  it('dots: one per day of the plan, last three late', () => {
    const p = pips(2, 15)
    expect(p).toHaveLength(15)
    expect(p.filter((x) => x.filled)).toHaveLength(2)
    expect(p.filter((x) => x.late)).toHaveLength(3)
    expect(pips(99, 15).every((x) => x.filled)).toBe(true)
  })

  it('filters, counts and sorts by urgency using the server state', () => {
    const items = [item('A', 'ok'), item('B', 'weak'), item('C', 'stop'), item('D', 'target', { days_done: 9 }), item('E', 'ok', { days_done: 9 })]
    expect(needsActionCount(items)).toBe(3)
    expect(needsActionCount(undefined)).toBe(0)
    expect(filterItems(items, 'act').map((i) => i.symbol)).toEqual(['B', 'C', 'D'])
    expect(filterItems(items, 'stop').map((i) => i.symbol)).toEqual(['C'])
    expect(filterItems(items, 'all')).toHaveLength(5)
    expect(sortItems(items).map((i) => i.symbol)).toEqual(['C', 'D', 'B', 'E', 'A'])
  })

  it('what to do is plain English for each state and survives nulls', () => {
    expect(whatToDo(item('KEI', 'stop', { return_pct: -3.5 }), 15)).toMatch(/−3.5% since you added it.*sell in Groww/)
    expect(whatToDo(item('KEI', 'target', { return_pct: 6 }), 15)).toMatch(/\+6.0%.*sell half at \+5%/)
    expect(whatToDo(item('KEI', 'time', { days_done: 13 }), 15)).toMatch(/Day 14 of 15/)
    expect(whatToDo(item('KEI', 'weak', { score_first: 78, score_today: 54 }), 15)).toMatch(/fell from 78 to 54/)
    expect(whatToDo(item('KEI', 'ok', { days_done: 3 }), 15)).toMatch(/12 trading days remain/)
    expect(whatToDo(item('KEI', 'ok', { return_pct: null, score_today: null }), 15)).not.toMatch(/NaN|null/)
  })

  it('parses the buy price box', () => {
    expect(parseBuyPrice('4,210')).toBe(4210)
    expect(parseBuyPrice('₹182.4')).toBe(182.4)
    expect(parseBuyPrice('  ')).toBeNull()
    expect(parseBuyPrice('abc')).toBeUndefined()
    expect(parseBuyPrice('-5')).toBeUndefined()
    expect(parseBuyPrice('0')).toBeUndefined()
  })
})

describe('edit form helpers', () => {
  const base = item('KEI', 'ok', { bought_on: '2026-11-02', buy_price: 4210, quantity: null, note: null })

  it('parses shares: empty clears, positive numbers pass, junk is refused', () => {
    expect(parseQuantity('')).toBeNull()
    expect(parseQuantity(' 1,250 ')).toBe(1250)
    expect(parseQuantity('2.5')).toBe(2.5)
    expect(parseQuantity('0')).toBeUndefined()
    expect(parseQuantity('-3')).toBeUndefined()
    expect(parseQuantity('abc')).toBeUndefined()
  })

  it('formats rupees with a real minus and a dash for unknown', () => {
    expect(fmtMoney(1250.4)).toBe('+₹1,250')
    expect(fmtMoney(-300)).toBe('−₹300')
    expect(fmtMoney(0)).toBe('₹0')
    expect(fmtMoney(null)).toBe('—')
    expect(fmtRupees(42100)).toBe('₹42,100')
    expect(fmtRupees(undefined)).toBe('—')
  })

  it('shows the buy date in words and a dash when it is missing or not a date', () => {
    expect(fmtBoughtOn('2026-10-28')).toMatch(/28 Oct 2026/)
    expect(fmtBoughtOn(null)).toBe('—')
    expect(fmtBoughtOn('')).toBe('—')
    expect(fmtBoughtOn('2026-13-45')).toBe('—')
    expect(fmtBoughtOn('not a date')).toBe('—')
  })

  it('today in India does not slip a day for late-evening UTC', () => {
    expect(todayIst(new Date('2026-11-09T20:00:00Z'))).toBe('2026-11-10')
    expect(todayIst(new Date('2026-11-09T10:00:00Z'))).toBe('2026-11-09')
  })

  it('sends only what changed', () => {
    const f = formFromItem(base)
    expect(buildPatch(base, f, '2026-11-09')).toEqual({ patch: {}, errors: {}, changed: false })
    const r = buildPatch(base, { ...f, quantity: '10', note: ' hi ' }, '2026-11-09')
    expect(r.patch).toEqual({ quantity: 10, note: 'hi' })
    expect(r.changed).toBe(true)
    expect(buildPatch(base, { ...f, price: '' }, '2026-11-09').patch).toEqual({ buy_price: null })
  })

  it('refuses a future date, a date over 120 days back, a bad price and bad shares in plain words', () => {
    const f = formFromItem(base)
    expect(buildPatch(base, { ...f, boughtOn: '2026-11-10' }, '2026-11-09').errors.boughtOn).toMatch(/future/)
    expect(buildPatch(base, { ...f, boughtOn: '2026-07-01' }, '2026-11-09').errors.boughtOn).toMatch(/120 days/)
    expect(buildPatch(base, { ...f, boughtOn: '' }, '2026-11-09').errors.boughtOn).toMatch(/Pick/)
    expect(buildPatch(base, { ...f, price: 'x' }, '2026-11-09').errors.price).toMatch(/number above 0/)
    expect(buildPatch(base, { ...f, quantity: '0' }, '2026-11-09').errors.quantity).toMatch(/shares/)
    expect(buildPatch(base, { ...f, boughtOn: '2026-11-05' }, '2026-11-09').patch).toEqual({ bought_on: '2026-11-05' })
  })

  it('does not re-send an old buy date that was not edited', () => {
    const old = item('KEI', 'ok', { bought_on: '2026-01-02' })
    const r = buildPatch(old, { ...formFromItem(old), quantity: '4' }, '2026-11-09')
    expect(r.errors).toEqual({})
    expect(r.patch).toEqual({ quantity: 4 })
  })
})

describe('what to do today (#630)', () => {
  const a = (kind: 'sell_all' | 'sell_rest' | 'sell_half' | 'watch' | 'hold', shares = 0) => ({ kind, shares, reason: 'r' })
  it('lists the urgent first and folds the holds into one line', () => {
    const items = [
      { symbol: 'PAYTM', action: a('watch') },
      { symbol: 'CAMS', action: a('hold') },
      { symbol: 'MANAPPURAM', action: a('sell_half', 12) },
      { symbol: 'IDEA', action: a('sell_all', 500) },
      { symbol: 'GONE', action: null },
    ] as unknown as WatchTrackerItem[]
    const out = todayActions(items)
    expect(out.act.map((x) => x.item.symbol)).toEqual(['IDEA', 'MANAPPURAM', 'PAYTM'])
    expect(out.hold).toEqual(['CAMS'])
  })
  it('says how many shares, and none for watch', () => {
    expect(actionText(a('sell_half', 12))).toBe('Sell half · 12 shares')
    expect(actionText(a('sell_all', 1))).toBe('Sell all · 1 share')
    expect(actionText(a('watch'))).toBe('Watch')
  })
  it('only an explicit false makes the buy date unknown', () => {
    expect(buyDateKnown({ buy_date_known: false })).toBe(false)
    expect(buyDateKnown({ buy_date_known: true })).toBe(true)
    expect(buyDateKnown({})).toBe(true)
  })
})

describe('Groww sync strip state (#666)', () => {
  // 4 Dec 2026, 17:30 IST
  const NOW = Date.parse('2026-12-04T12:00:00Z')
  const ok = { configured: true, last_status: 'complete', last_success_at: '2026-12-04T11:56:00Z' } // 17:26 IST

  it('is up to date when the last good sync was today in IST', () => {
    expect(syncState(ok, false, NOW)).toBe('fresh')
  })

  it('uses the IST day: 00:10 IST is today even though it is the previous day in UTC', () => {
    expect(syncState({ ...ok, last_success_at: '2026-12-03T18:40:00Z' }, false, NOW)).toBe('fresh')
    expect(syncState({ ...ok, last_success_at: '2026-12-03T18:20:00Z' }, false, NOW)).toBe('old')
  })

  it('is old data when the last good sync was on an earlier day', () => {
    expect(syncState({ ...ok, last_success_at: '2026-12-02T10:05:00Z' }, false, NOW)).toBe('old')
  })

  it('is failed when the last sync failed or was partial, or this Refresh failed', () => {
    expect(syncState({ ...ok, last_status: 'failed' }, false, NOW)).toBe('failed')
    expect(syncState({ ...ok, last_status: 'partial' }, false, NOW)).toBe('failed')
    expect(syncState(ok, true, NOW)).toBe('failed')
  })

  it('is not set up without keys, whatever the history says', () => {
    expect(syncState({ ...ok, configured: false, last_status: 'failed' }, true, NOW)).toBe('off')
  })

  it('is never synced when keys exist but no sync has succeeded', () => {
    expect(syncState({ configured: true, last_status: null, last_success_at: null }, false, NOW)).toBe('never')
  })

  it('has a plain badge word for every state', () => {
    expect(SYNC_BADGE).toEqual({
      fresh: 'Up to date',
      old: 'Old data',
      failed: 'Failed',
      off: 'Not set up',
      never: 'Not synced',
    })
  })

  it('says "today" for a sync today and the date otherwise', () => {
    expect(fmtSyncStamp('2026-12-04T11:56:00Z', NOW)).toBe('today, 17:26 IST')
    expect(fmtSyncStamp('2026-12-02T10:05:00Z', NOW)).toBe('2 Dec, 15:35 IST')
    expect(fmtSyncStamp(null, NOW)).toBeNull()
  })
})

describe('Groww check and totals wording (#685)', () => {
  it('says what the last good sync brought in', () => {
    expect(fillsText({ holdings_count: 6, fills_status: 'ok', fills_count: 6 })).toBe("6 holdings · today's trades read (6 fills)")
    expect(fillsText({ holdings_count: 1, fills_status: 'ok', fills_count: 0 })).toBe("1 holding · no trades today")
    expect(fillsText({ holdings_count: 6, fills_status: 'failed', fills_count: null })).toBe(
      "6 holdings · today's trades could not be read",
    )
    expect(fillsText({ holdings_count: null, fills_status: null, fills_count: null })).toBeNull()
  })

  it('has a plain label for every check result', () => {
    expect(RECONCILE_LABEL).toEqual({
      match: 'Same as Groww',
      fills: "Today's trades explain it",
      check: 'Check this',
      unmatched: 'Not matched',
    })
  })

  it('says which close the totals use and what is left out', () => {
    const base = { invested: 1500, value: 1550, pnl: 50, pnl_pct: 3.3, priced: 2, older_price: 0, no_price: 0 }
    expect(totalsNote({ ...base, price_date: '2026-12-04' })).toBe('Valued at the 4 Dec close.')
    expect(totalsNote({ ...base, price_date: '2026-12-04', older_price: 1, no_price: 2 })).toBe(
      'Valued at the 4 Dec close. 1 stock has an older close and 2 have no price, so they are not added.',
    )
    expect(totalsNote({ ...base, price_date: null, priced: 0, no_price: 1 })).toBe(
      'No closing prices yet. 1 stock has no price, so it is not added.',
    )
  })
})
