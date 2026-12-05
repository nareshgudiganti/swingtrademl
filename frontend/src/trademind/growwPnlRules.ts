// #715: filtering and totals for the uploaded Groww P&L report. Pure, so each number can be tested.

import type { GrowwPnl, GrowwPnlTrade } from '../api/types'

export type PnlPeriod = 'week' | 'month' | 'quarter' | 'fy' | 'lastfy' | 'all' | 'custom'
export const PNL_PERIODS: { id: PnlPeriod; label: string }[] = [
  { id: 'week', label: '7 days' },
  { id: 'month', label: '30 days' },
  { id: 'quarter', label: 'This quarter' },
  { id: 'fy', label: 'This financial year' },
  { id: 'lastfy', label: 'Last financial year' },
  { id: 'all', label: 'All' },
  { id: 'custom', label: 'Pick dates' },
]
export type PnlResult = 'all' | 'profit' | 'loss'
export type PnlKind = 'all' | 'delivery' | 'intraday'
export type PnlFilter = { period: PnlPeriod; from: string; to: string; stock: string; result: PnlResult; kind: PnlKind }

const iso = (d: Date) => d.toISOString().slice(0, 10)
const day = (y: number, m: number, d: number) => iso(new Date(Date.UTC(y, m, d)))

/** [from, to] for a period, counted back from `today` (YYYY-MM-DD). The financial year starts 1 April. */
export function periodRange(period: PnlPeriod, today: string, from = '', to = ''): [string, string] {
  const [y = 1970, m = 1, d = 1] = today.split('-').map(Number)
  const fy = m >= 4 ? y : y - 1
  switch (period) {
    case 'week':
      return [day(y, m - 1, d - 6), today]
    case 'month':
      return [day(y, m - 1, d - 29), today]
    case 'quarter':
      return [day(y, Math.floor((m - 1) / 3) * 3, 1), today]
    case 'fy':
      return [day(fy, 3, 1), today]
    case 'lastfy':
      return [day(fy - 1, 3, 1), day(fy, 2, 31)]
    case 'custom':
      return [from || '0000-01-01', to || '9999-12-31']
    default:
      return ['0000-01-01', '9999-12-31']
  }
}

export const isIntraday = (t: GrowwPnlTrade) => /intraday/i.test(t.remark ?? '')

export function filterTrades(trades: GrowwPnlTrade[], f: PnlFilter, today: string): GrowwPnlTrade[] {
  const [from, to] = periodRange(f.period, today, f.from, f.to)
  const q = f.stock.trim().toLowerCase()
  return trades.filter(
    (t) =>
      t.sell_date >= from &&
      t.sell_date <= to &&
      (!q || t.name.toLowerCase().includes(q)) &&
      (f.result === 'all' || (f.result === 'profit' ? t.pnl > 0 : t.pnl < 0)) &&
      (f.kind === 'all' || (f.kind === 'intraday' ? isIntraday(t) : !isIntraday(t))),
  )
}

const turnover = (trades: GrowwPnlTrade[]) => trades.reduce((s, t) => s + t.buy_value + t.sell_value, 0)

/** Profit, charges and win rate of the shown trades. Groww gives charges only as one total for the whole file,
 *  so a part of the file gets a share of them by traded value, marked estimated. */
export function summarise(shown: GrowwPnlTrade[], all: GrowwPnlTrade[], file: GrowwPnl['file']) {
  const profit = shown.reduce((s, t) => s + t.pnl, 0)
  const inFile = file ? all.filter((t) => t.sell_date >= file.period_start && t.sell_date <= file.period_end) : []
  const whole = inFile.length > 0 && shown.length === inFile.length && shown.every((t) => inFile.includes(t))
  const total = file?.charges_total ?? null
  const charges =
    total == null || turnover(inFile) <= 0 ? null : whole ? total : (total * turnover(shown)) / turnover(inFile)
  const wins = shown.filter((t) => t.pnl > 0).length
  return {
    profit,
    charges,
    chargesExact: whole,
    net: charges == null ? null : profit - charges,
    trades: shown.length,
    winPct: shown.length ? (wins / shown.length) * 100 : null,
  }
}

export type PnlGroup = { key: string; label: string; trades: number; quantity: number; pnl: number; buy: number }

export function groupBy(shown: GrowwPnlTrade[], by: 'stock' | 'month'): PnlGroup[] {
  const out = new Map<string, PnlGroup>()
  for (const t of shown) {
    const key = by === 'stock' ? t.isin : t.sell_date.slice(0, 7)
    const label =
      by === 'stock'
        ? t.name
        : new Date(`${key}-01T00:00:00Z`).toLocaleDateString('en-IN', { month: 'short', year: 'numeric', timeZone: 'UTC' })
    const g = out.get(key) ?? { key, label, trades: 0, quantity: 0, pnl: 0, buy: 0 }
    g.trades += 1
    g.quantity += t.quantity
    g.pnl += t.pnl
    g.buy += t.buy_value
    out.set(key, g)
  }
  const rows = [...out.values()]
  return by === 'stock' ? rows.sort((a, b) => b.pnl - a.pnl) : rows.sort((a, b) => b.key.localeCompare(a.key))
}

export const daysHeld = (t: GrowwPnlTrade): number | null =>
  t.buy_date ? Math.round((Date.parse(t.sell_date) - Date.parse(t.buy_date)) / 86_400_000) : null

/** The shown trades as a spreadsheet file's text. A name starting like a formula is kept as plain text. */
export function toCsv(shown: GrowwPnlTrade[]): string {
  const cell = (v: unknown) => {
    const s = v == null ? '' : String(v)
    const safe = typeof v === 'string' && /^[=+\-@]/.test(s) ? `'${s}` : s
    return /[",\n]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe
  }
  const head = ['Stock', 'Shares', 'Bought on', 'Buy price', 'Sold on', 'Sell price', 'Days held', 'Profit', 'Note']
  const rows = shown.map((t) =>
    [t.name, t.quantity, t.buy_date, t.buy_price, t.sell_date, t.sell_price, daysHeld(t), t.pnl, t.remark].map(cell),
  )
  return [head, ...rows].map((r) => r.join(',')).join('\n')
}
