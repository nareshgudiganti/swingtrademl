// Groww Tracker (pages/GrowwTracker.tsx): pure helpers for labels, filters, sorting, the stop-to-target bar and the
// "what to do" sentence. The status of each stock (stop / target / time / weak / ok) comes from the server and is
// never recomputed here. Every number can be null: show a dash, never NaN.

import { ApiError } from '../api/client'
import type { SoldRecord, TrackerAction, TrackerState, TrackerTotals, WatchTrackerItem } from '../api/types'
import { levels } from './pages/positionLevels'
import { halfText, stopText, targetText } from './tradingRules'

// A bare HTTP phrase ("Forbidden", "Internal Server Error") is not a sentence the owner can use.
const BARE_HTTP_PHRASE =
  /^(bad request|unauthorized|forbidden|not found|conflict|too many requests|internal server error|bad gateway|service unavailable|gateway timeout)$/i

/** What the owner reads when a Groww call is refused or breaks: the server's own plain sentence when it wrote one,
 *  otherwise a plain sentence for the status (403, 409, 429, 503), otherwise "Groww did not answer". */
export function refusalText(e: unknown): string {
  const msg = e instanceof Error ? e.message.trim() : ''
  const status = e instanceof ApiError ? e.status : null
  const serverError = status != null && status >= 500 && status !== 503
  const usable = msg !== '' && !BARE_HTTP_PHRASE.test(msg) && !serverError && !(e instanceof TypeError)
  if (usable) return msg.replace(/[.]$/, '')
  if (status === 403) return "This is a private account. You don't have access"
  if (status === 409) return 'Groww is busy or has no account to update right now'
  if (status === 429) return 'Groww was refreshed less than a minute ago. Try again soon'
  if (status === 503) return 'Groww is not connected yet. Add the Groww keys on the server first'
  return 'Groww did not answer'
}

// The stop, half-profit and target percentages come from the server: use `levels()` (pages/positionLevels.ts).
export { levels } from './pages/positionLevels'
/** The bar runs from -6% to +10%, so a stock past the stop or target still sits on it. */
export const BAR_LO = -6
export const BAR_HI = 10

export const STATE_LABEL: Record<TrackerState, string> = {
  stop: 'Near stop-loss',
  target: 'Reaching target',
  time: 'Time almost up',
  weak: 'Score falling',
  ok: 'On track',
}

/** The four "act today" cards, in the order of the mockup. */
export const ACT_CARDS: { state: Exclude<TrackerState, 'ok'>; title: string }[] = [
  { state: 'stop', title: 'Near stop-loss' },
  { state: 'target', title: 'Reaching target' },
  { state: 'time', title: 'Days almost done' },
  { state: 'weak', title: 'Score falling' },
]

export type TrackerFilter = 'all' | 'act' | Exclude<TrackerState, 'ok'>

export const FILTERS: { id: TrackerFilter; label: string }[] = [
  { id: 'all', label: 'All' },
  { id: 'act', label: 'Needs action' },
  { id: 'stop', label: 'Near stop-loss' },
  { id: 'target', label: 'Reaching target' },
  { id: 'time', label: 'Days almost done' },
  { id: 'weak', label: 'Score falling' },
]

function matchesFilter(item: WatchTrackerItem, filter: TrackerFilter): boolean {
  if (filter === 'all') return true
  if (isNotHeld(item)) return false // not owned any more: no warnings
  if (filter === 'act') return item.state !== 'ok'
  return item.state === filter
}

export function filterItems(items: WatchTrackerItem[], filter: TrackerFilter): WatchTrackerItem[] {
  return items.filter((i) => matchesFilter(i, filter))
}

/** How many stocks need action (anything but "on track"). Drives the menu badge. */
export function needsActionCount(items: readonly WatchTrackerItem[] | undefined): number {
  return (items ?? []).filter((i) => !isNotHeld(i) && i.state !== 'ok').length
}

export function symbolsIn(items: WatchTrackerItem[], state: TrackerState): string[] {
  return items.filter((i) => !isNotHeld(i) && i.state === state).map((i) => i.symbol)
}

const URGENCY: Record<TrackerState, number> = { stop: 0, target: 1, time: 2, weak: 3, ok: 4 }
// A stock Groww no longer lists sorts last: it is not owned, so nothing about it is urgent.
const urgency = (i: WatchTrackerItem): number => (isNotHeld(i) ? 5 : URGENCY[i.state])

/** Stocks that need action first (stop, target, time, weak), then by most days done, then by symbol. */
export function sortItems(items: WatchTrackerItem[]): WatchTrackerItem[] {
  return [...items].sort(
    (a, b) => urgency(a) - urgency(b) || b.days_done - a.days_done || a.symbol.localeCompare(b.symbol),
  )
}

const isNum = (x: number | null | undefined): x is number => typeof x === 'number' && Number.isFinite(x)

/** "+3.2%", "−1.0%" (real minus sign) or "—" when unknown. */
export function fmtPct(x: number | null | undefined, digits = 1): string {
  if (!isNum(x)) return '—'
  const t = Math.abs(x).toFixed(digits)
  const zero = Number(t) === 0
  return `${x < 0 && !zero ? '−' : x > 0 && !zero ? '+' : ''}${t}%`
}

/** "₹4,210" (up to 2 decimals for cheap stocks) or "—". */
export function fmtPrice(x: number | null | undefined): string {
  if (!isNum(x)) return '—'
  return `₹${x.toLocaleString('en-IN', { maximumFractionDigits: x >= 1000 ? 0 : 2 })}`
}

/** The price now, or "no price yet": a stock with no price (or a zero) never shows a made-up value of 0. */
export function fmtNowPrice(x: number | null | undefined): string {
  return isNum(x) && x > 0 ? fmtPrice(x) : 'no price yet'
}

export function signClass(x: number | null | undefined): 'pos' | 'neg' | 'dim' {
  if (!isNum(x) || x === 0) return 'dim'
  return x > 0 ? 'pos' : 'neg'
}

/** Stop and target prices, only when the entry price is known. */
export function stopTarget(entry: number | null | undefined): { stop: number; target: number } | null {
  if (!isNum(entry) || entry <= 0) return null
  const { stop, target } = levels()
  return { stop: entry * (1 + stop / 100), target: entry * (1 + target / 100) }
}

/** Where a value (in percent) sits on the stop-to-target bar, 0..100 (clamped). Null when unknown. */
export function barPosition(ret: number | null | undefined): number | null {
  if (!isNum(ret)) return null
  const x = Math.max(BAR_LO, Math.min(BAR_HI, ret))
  return ((x - BAR_LO) / (BAR_HI - BAR_LO)) * 100
}

export type DeltaView = { arrow: '▲' | '▼' | '–'; text: string; tone: 'pos' | 'neg' | 'dim' }

/** The up/down change in score since the day before. */
export function deltaView(delta: number | null | undefined): DeltaView {
  if (!isNum(delta)) return { arrow: '–', text: '—', tone: 'dim' }
  const r = Math.round(Math.abs(delta))
  if (delta > 0 && r > 0) return { arrow: '▲', text: String(r), tone: 'pos' }
  if (delta < 0 && r > 0) return { arrow: '▼', text: String(r), tone: 'neg' }
  return { arrow: '–', text: '0', tone: 'dim' }
}

export function scoreText(x: number | null | undefined): string {
  return isNum(x) ? String(Math.round(x)) : '—'
}

/** The day the stock is on: the day it was added is Day 1. */
export function dayNumber(item: Pick<WatchTrackerItem, 'days_done' | 'day_number'>): number {
  return item.day_number ?? item.days_done + 1
}

/** One dot per trading day of the plan; the last three are "late" (amber). */
export function pips(daysDone: number, horizon: number): { filled: boolean; late: boolean }[] {
  const n = Math.max(1, Math.round(horizon))
  const done = Math.max(0, Math.min(n, Math.round(daysDone)))
  return Array.from({ length: n }, (_, i) => ({ filled: i + 1 <= done, late: i + 1 > n - 3 }))
}

/** Plain-English "what to do", by the server's status. */
export function whatToDo(item: WatchTrackerItem, horizon: number): string {
  if (isNotHeld(item)) return `Groww no longer lists ${item.symbol}, so it is not counted as held and has no warnings. If you did sell it, record the sale to keep the result.`
  const ret = fmtPct(item.return_pct)
  const left = Math.max(0, horizon - item.days_done)
  switch (item.state) {
    case 'stop':
      return `${item.symbol} is ${ret} since you added it. The stop-loss is at ${stopText()}. If your Groww price is lower than this, sell in Groww to protect your money.`
    case 'target':
      return `${item.symbol} is ${ret}. The plan says sell half at ${halfText()} and the rest at ${targetText()}. Check Groww and book profit.`
    case 'time':
      return `Day ${dayNumber(item)} of ${horizon}. The plan is to exit by day ${horizon}, so decide this week.`
    case 'weak':
      return `The model score fell from ${scoreText(item.score_first)} to ${scoreText(item.score_today)} since you added it. The model likes it less each day. Price is ${ret}.`
    default:
      return `No action needed. Price is ${ret}, the score is ${scoreText(item.score_today)}, and ${left} trading days remain.`
  }
}

/** Parse the buy-price box. Empty text clears the price (null); anything unusable returns undefined. */
export function parseBuyPrice(text: string): number | null | undefined {
  const t = text.replace(/[₹,\s]/g, '')
  if (t === '') return null
  const n = Number(t)
  return Number.isFinite(n) && n > 0 ? n : undefined
}

/** Shares: empty clears (null); a number above 0 is kept; anything else is unusable (undefined). */
export function parseQuantity(text: string): number | null | undefined {
  const t = text.replace(/[,\s]/g, '')
  if (t === '') return null
  const n = Number(t)
  return Number.isFinite(n) && n > 0 && n <= 1e9 ? n : undefined
}

/** Signed rupees: "+₹1,250", "−₹300", or "—" when unknown. */
export function fmtMoney(x: number | null | undefined): string {
  if (!isNum(x)) return '—'
  const t = `₹${Math.abs(x).toLocaleString('en-IN', { maximumFractionDigits: 0 })}`
  return x <= -0.5 ? `−${t}` : x >= 0.5 ? `+${t}` : t
}

/** Plain rupees without a sign (for "invested"), or "—". */
export function fmtRupees(x: number | null | undefined): string {
  if (!isNum(x)) return '—'
  return `₹${x.toLocaleString('en-IN', { maximumFractionDigits: 0 })}`
}

/** A buy date (YYYY-MM-DD) as "28 Oct 2026", or "—" when missing or not a date. */
export function fmtBoughtOn(iso: string | null | undefined): string {
  if (!iso || !/^\d{4}-\d{2}-\d{2}$/.test(iso)) return '—'
  const d = new Date(`${iso}T00:00:00Z`)
  if (Number.isNaN(d.getTime())) return '—'
  return d.toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' })
}

/** The server refuses a buy date further back than this. */
const MAX_BACKDATE_DAYS = 120

const addDaysIso = (iso: string, days: number): string => {
  const d = new Date(`${iso}T00:00:00Z`)
  d.setUTCDate(d.getUTCDate() + days)
  return d.toISOString().slice(0, 10)
}

/** Today's calendar date in India (YYYY-MM-DD), whatever the browser's time zone. */
export function todayIst(now: Date = new Date()): string {
  return new Date(now.getTime() + 5.5 * 3600 * 1000).toISOString().slice(0, 10)
}

export type EditForm = { boughtOn: string; price: string; quantity: string; note: string }
export type EditPatch = { buy_price?: number | null; quantity?: number | null; bought_on?: string; note?: string | null }
export type EditResult = { patch: EditPatch; errors: Partial<Record<keyof EditForm, string>>; changed: boolean }

export function formFromItem(item: WatchTrackerItem): EditForm {
  return {
    boughtOn: item.bought_on ?? '',
    price: isNum(item.buy_price) ? String(item.buy_price) : '',
    quantity: isNum(item.quantity) ? String(item.quantity) : '',
    note: item.note ?? '',
  }
}

/**
 * Check the edit form and build the request. Only fields the person changed are sent, so an old buy date is never
 * re-sent (the server refuses dates more than 120 days back) unless the person edited it.
 */
export function buildPatch(item: WatchTrackerItem, form: EditForm, today: string = todayIst()): EditResult {
  const errors: EditResult['errors'] = {}
  const patch: EditPatch = {}
  const orig = formFromItem(item)

  if (form.boughtOn !== orig.boughtOn) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(form.boughtOn)) errors.boughtOn = 'Pick the day you bought it.'
    else if (form.boughtOn > today) errors.boughtOn = 'The buy date cannot be in the future.'
    else if (form.boughtOn < addDaysIso(today, -MAX_BACKDATE_DAYS)) errors.boughtOn = `The buy date cannot be more than ${MAX_BACKDATE_DAYS} days ago.`
    else patch.bought_on = form.boughtOn
  }
  if (form.price.trim() !== orig.price.trim()) {
    const p = parseBuyPrice(form.price)
    if (p === undefined) errors.price = 'Type a number above 0, like 4210 or 182.4.'
    else patch.buy_price = p
  }
  if (form.quantity.trim() !== orig.quantity.trim()) {
    const q = parseQuantity(form.quantity)
    if (q === undefined) errors.quantity = 'Type the number of shares, above 0, like 10.'
    else patch.quantity = q
  }
  if (form.note.trim() !== orig.note.trim()) patch.note = form.note.trim() === '' ? null : form.note.trim()

  return { patch, errors, changed: Object.keys(patch).length > 0 }
}

/** The sell request for the Sold form: quantity is sent only when typed (or when Groww shows fewer shares). */
/** The sale request. `pendingQty` is the unconfirmed Groww count the screen showed: the server refuses the sale if
 *  that count has changed since, so a retried request (say, after a lost answer) is never recorded twice. */
export function saleBody(
  sellPrice: string,
  soldOn: string,
  qtyText: string,
  pendingQty?: number | null,
): { sell_price: number; sold_on: string; quantity?: number; pending_qty?: number } {
  const q = Number(qtyText)
  return {
    sell_price: Number(sellPrice),
    sold_on: soldOn,
    ...(qtyText.trim() !== '' ? { quantity: q } : {}),
    ...(pendingQty != null && pendingQty > 0 ? { pending_qty: pendingQty } : {}),
  }
}

/** Groww no longer lists this stock. */
export const isNotHeld = (i: WatchTrackerItem): boolean => i.held_state === 'not_held'
/** Quantity and price come from Groww on every sync, so they cannot be typed in. A row is linked to Groww when it
 *  was added from Groww, or when a sync has seen it (held or not held): a hand-entered row that a sync linked keeps
 *  source "manual", and the server refuses an edit of its shares or price. Missing or "unknown" stays hand-entered. */
export const isGrowwRow = (i: WatchTrackerItem): boolean =>
  i.source === 'groww' || i.held_state === 'held' || i.held_state === 'not_held'

const IST_MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
/** "21 Nov, 15:35 IST" from an ISO time; null when missing or not a time. */
export function fmtIstStamp(iso: string | null | undefined): string | null {
  if (!iso) return null
  const t = new Date(iso).getTime()
  if (!Number.isFinite(t)) return null
  const d = new Date(t + 5.5 * 3600 * 1000)
  const hh = String(d.getUTCHours()).padStart(2, '0')
  const mm = String(d.getUTCMinutes()).padStart(2, '0')
  return `${d.getUTCDate()} ${IST_MONTHS[d.getUTCMonth()]}, ${hh}:${mm} IST`
}

/** "7 Nov" from a YYYY-MM-DD date; null when missing. */
export function fmtDayMonth(ymd: string | null | undefined): string | null {
  const m = /^\d{4}-(\d{2})-(\d{2})$/.exec(ymd ?? '')
  if (!m) return null
  const month = IST_MONTHS[Number(m[1]) - 1]
  return month ? `${Number(m[2])} ${month}` : null
}

/** True for a stock the person put on the list themselves: its shares and price do not come from Groww. */
export function typedIn(item: WatchTrackerItem): boolean {
  return item.source === 'manual'
}

export function entryNote(item: WatchTrackerItem): string {
  if (item.entry_source === 'your_price') return typedIn(item) ? 'Price you typed in' : 'Your Groww price'
  if (item.entry_source === 'added_close') return 'Close on the day you added it'
  return 'Not known yet'
}

export interface PortfolioSummary {
  /** Money put in, rupees: only stocks with an entry price and shares count. */
  invested: number
  /** Gain or loss since buying, rupees, and as a % of the money put in. */
  totalReturn: number
  totalReturnPct: number | null
  /** Change since yesterday's close, rupees, and as a % of yesterday's value. */
  dayReturn: number
  dayReturnPct: number | null
  /** How many stocks had shares + prices entered (the rest are left out of the sums). */
  counted: number
}

/** Totals for the strip above the table. Display only: stocks without shares or prices are left out, never guessed. */
export function portfolioSummary(items: readonly WatchTrackerItem[]): PortfolioSummary | null {
  let invested = 0
  let totalReturn = 0
  let dayReturn = 0
  let yesterday = 0
  let counted = 0
  for (const i of items) {
    if (isNotHeld(i)) continue // Groww says it is not held any more: not part of what you hold
    if (!isNum(i.invested) || !isNum(i.profit_amount)) continue
    counted += 1
    invested += i.invested
    totalReturn += i.profit_amount
    if (isNum(i.last_price) && isNum(i.today_pct) && isNum(i.quantity) && i.today_pct > -100) {
      const prev = i.last_price / (1 + i.today_pct / 100)
      dayReturn += (i.last_price - prev) * i.quantity
      yesterday += prev * i.quantity
    }
  }
  if (counted === 0) return null
  return {
    invested,
    totalReturn,
    totalReturnPct: invested > 0 ? (totalReturn / invested) * 100 : null,
    dayReturn,
    dayReturnPct: yesterday > 0 ? (dayReturn / yesterday) * 100 : null,
    counted,
  }
}

export interface SoldSummary {
  /** Money put into the stocks that were sold (only those with shares entered). */
  invested: number
  /** Money gained or lost on them, rupees and as a % of what was put in. */
  profit: number
  profitPct: number | null
  /** Sales with a known result: how many made money out of how many. */
  wins: number
  decided: number
  /** Sales left out of the rupee totals because no shares were entered. */
  withoutShares: number
  /** How many sales, and how many different stocks they were. */
  count: number
  stocks: number
  /** Days held: the average over all sales, and the longest one. Null when there are no sales. */
  avgDays: number | null
  longest: { symbol: string; days: number } | null
  /** Best and worst sale in rupees. Only sales with shares entered can be ranked; never guessed. */
  best: { symbol: string; profit: number } | null
  worst: { symbol: string; profit: number } | null
}

/** Totals for the Sold records strip. Rupee totals count only sales with shares entered; never guessed. */
export function soldSummary(items: readonly SoldRecord[]): SoldSummary {
  let invested = 0
  let profit = 0
  let wins = 0
  let decided = 0
  let withoutShares = 0
  let daySum = 0
  let dayCount = 0
  let longest: SoldSummary['longest'] = null
  let best: SoldSummary['best'] = null
  let worst: SoldSummary['worst'] = null
  let ranked = 0
  for (const i of items) {
    if (isNum(i.days_held)) {
      daySum += i.days_held
      dayCount += 1
      if (!longest || i.days_held > longest.days) longest = { symbol: i.symbol, days: i.days_held }
    }
    if (isNum(i.profit_amount)) {
      ranked += 1
      if (!best || i.profit_amount > best.profit) best = { symbol: i.symbol, profit: i.profit_amount }
      if (!worst || i.profit_amount < worst.profit) worst = { symbol: i.symbol, profit: i.profit_amount }
    }
    if (i.result) {
      decided += 1
      if (i.result === 'win') wins += 1
    }
    if (isNum(i.invested) && isNum(i.profit_amount)) {
      invested += i.invested
      profit += i.profit_amount
    } else withoutShares += 1
  }
  return {
    invested,
    profit,
    profitPct: invested > 0 ? (profit / invested) * 100 : null,
    wins,
    decided,
    withoutShares,
    count: items.length,
    stocks: new Set(items.map((i) => i.symbol)).size,
    avgDays: dayCount > 0 ? daySum / dayCount : null,
    longest,
    best,
    // With one ranked sale there is no "worst": it would only repeat the best.
    worst: ranked > 1 ? worst : null,
  }
}

// ---- What to do today (#630) ---------------------------------------------------------------------------

const ACTION_WORD: Record<TrackerAction['kind'], string> = {
  sell_all: 'Sell all',
  sell_rest: 'Sell the rest',
  sell_half: 'Sell half',
  watch: 'Watch',
  hold: 'Hold',
}
const ACTION_RANK: Record<TrackerAction['kind'], number> = { sell_all: 0, sell_rest: 1, sell_half: 2, watch: 3, hold: 4 }

/** "Sell half", "Watch"… for an action from the server. */
export function actionWord(a: TrackerAction): string {
  return ACTION_WORD[a.kind]
}

/** "Sell half · 12 shares" or "Watch" (no share count when nothing is to be sold). */
export function actionText(a: TrackerAction): string {
  if (a.shares <= 0) return actionWord(a)
  return `${actionWord(a)} · ${a.shares.toLocaleString('en-IN')} ${a.shares === 1 ? 'share' : 'shares'}`
}

/** The "What to do today" list: held stocks with something to do, most urgent first, and the ones to hold. */
export function todayActions(items: WatchTrackerItem[]): {
  act: { item: WatchTrackerItem; action: TrackerAction }[]
  hold: string[]
} {
  const act: { item: WatchTrackerItem; action: TrackerAction }[] = []
  const hold: string[] = []
  for (const item of items) {
    const a = item.action
    if (!a) continue
    if (a.kind === 'hold') hold.push(item.symbol)
    else act.push({ item, action: a })
  }
  act.sort((x, y) => ACTION_RANK[x.action.kind] - ACTION_RANK[y.action.kind] || x.item.symbol.localeCompare(y.item.symbol))
  hold.sort()
  return { act, hold }
}

/** False only when the server says the buy date is unknown (a Groww stock first seen without a buy fill). */
export function buyDateKnown(item: Pick<WatchTrackerItem, 'buy_date_known'>): boolean {
  return item.buy_date_known !== false
}

/** The Groww sync strip's colour (#666): green today, amber an earlier day, red failed, grey no keys. */
export type SyncState = 'fresh' | 'old' | 'failed' | 'off' | 'never'

export const SYNC_BADGE: Record<SyncState, string> = {
  fresh: 'Up to date',
  old: 'Old data',
  failed: 'Failed',
  off: 'Not set up',
  never: 'Not synced',
}

const IST_MS = 5.5 * 3600 * 1000
const istDay = (ms: number) => Math.floor((ms + IST_MS) / 86_400_000)

type SyncFacts = { configured: boolean; last_status: string | null; last_success_at: string | null }

/** `failedNow` = the Refresh just pressed failed. Missing keys win over any history. */
export function syncState(g: SyncFacts, failedNow: boolean, nowMs: number = Date.now()): SyncState {
  if (!g.configured) return 'off'
  if (failedNow || g.last_status === 'failed' || g.last_status === 'partial') return 'failed'
  const t = g.last_success_at ? new Date(g.last_success_at).getTime() : NaN
  if (!Number.isFinite(t)) return 'never'
  return istDay(t) === istDay(nowMs) ? 'fresh' : 'old'
}

/** "today, 17:26 IST" for a sync on today's IST date, else "2 Dec, 15:35 IST". */
export function fmtSyncStamp(iso: string | null | undefined, nowMs: number = Date.now()): string | null {
  const stamp = fmtIstStamp(iso)
  if (!stamp || !iso) return stamp
  return istDay(new Date(iso).getTime()) === istDay(nowMs) ? `today, ${stamp.split(', ')[1]}` : stamp
}

/** #685: what the last good Groww sync brought in, for the strip; null before any good sync. */
export function fillsText(g: {
  holdings_count?: number | null
  fills_status?: string | null
  fills_count?: number | null
}): string | null {
  if (g.holdings_count == null) return null
  const holdings = `${g.holdings_count} ${g.holdings_count === 1 ? 'holding' : 'holdings'}`
  if (g.fills_status === 'failed') return `${holdings} · today's trades could not be read`
  if (g.fills_status !== 'ok') return holdings
  if (!g.fills_count) return `${holdings} · no trades today`
  return `${holdings} · today's trades read (${g.fills_count} ${g.fills_count === 1 ? 'fill' : 'fills'})`
}

export const RECONCILE_LABEL: Record<'match' | 'fills' | 'check' | 'unmatched', string> = {
  match: 'Same as Groww',
  fills: "Today's trades explain it",
  check: 'Check this',
  unmatched: 'Not matched',
}

const stocks = (n: number, verb: [string, string]) => `${n} ${n === 1 ? `stock ${verb[0]}` : verb[1]}`

/** #685: which close the totals use, and which held stocks are left out (never mixed in at another date). */
export function totalsNote(t: Pick<TrackerTotals, 'price_date' | 'older_price' | 'no_price'> & Partial<TrackerTotals>): string {
  const head = t.price_date ? `Valued at the ${fmtDayMonth(t.price_date)} close.` : 'No closing prices yet.'
  const parts: string[] = []
  if (t.older_price) parts.push(stocks(t.older_price, ['has an older close', 'have an older close']))
  if (t.no_price) parts.push(parts.length ? `${t.no_price} ${t.no_price === 1 ? 'has' : 'have'} no price` : stocks(t.no_price, ['has no price', 'have no price']))
  if (!parts.length) return head
  const one = t.older_price + t.no_price === 1
  return `${head} ${parts.join(' and ')}, so ${one ? 'it is' : 'they are'} not added.`
}
