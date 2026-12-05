// The Groww Tracker for the Groww owner (#715, owner decision 5 Dec): your Groww holdings and what the app thinks
// about each one, a popup for details, and a Reports tab beside it. Trade activity, import, reconciliation and sold
// records are switched off (their code stays). Read only: you act in Groww; nothing here places an order.

import { useEffect, useState } from 'react'

import type { GrowwDetails, WatchTracker, WatchTrackerItem } from '../api/types'
import { GrowwSyncStrip } from './GrowwSyncStrip'
import StockLink from './StockLink'
import { halfOutPrice, halfText, plan, stopText, targetText } from './tradingRules'
import {
  actionText,
  deltaView,
  fmtBoughtOn,
  fmtDayMonth,
  fmtMoney,
  fmtNowPrice,
  fmtPct,
  fmtPrice,
  fmtRupees,
  isNotHeld,
  portfolioSummary,
  totalsNote,
  scoreText,
  signClass,
} from './trackerRules'

/** Why a stock has no score, in plain words; null when it has one. */
export function noScoreText(k: WatchTrackerItem): string | null {
  if (k.score_today != null) return null
  if (k.security_unresolved) return 'Stock not matched'
  const state = (k as WatchTrackerItem & { score_state?: string }).score_state
  if (state === 'not_in_coverage') return 'Not in research coverage'
  if (state === 'research_pending') return "Today's score not ready yet"
  if (state === 'missing') return 'Score missing'
  return 'No score yet'
}

/** The price to SHOW: the app's own, else the dated close from the Groww report. Never used for advice. */
export function shownPrice(k: WatchTrackerItem) {
  const own = k.last_price != null && k.last_price > 0
  const price = own ? k.last_price : (k.report_price ?? null)
  const paid = k.buy_price
  const qty = k.quantity
  const known = price != null && paid != null && qty != null
  return {
    price,
    from: !own && price != null ? (k.report_price_date ?? null) : null,
    profit: own ? k.profit_amount : known ? (price - paid) * qty : null,
    pct: own ? k.return_pct : known && paid > 0 ? (price / paid - 1) * 100 : null,
    value: price != null && qty != null ? price * qty : null,
  }
}

const noPrice = (k: WatchTrackerItem) => k.last_price == null || k.last_price <= 0

/** What to do: the app's action word, or why there is none. */
export function doText(k: WatchTrackerItem): string {
  // Without a price there is nothing to judge a "Hold" on: say so instead of advising.
  if (noPrice(k)) return 'No price: check in Groww'
  if (k.action) return actionText(k.action)
  return noScoreText(k) ?? '—'
}

const ACTION_TONE: Record<string, string> = { sell_all: 'neg', sell_half: 'pos', watch: 'warn' }

function Row({ k, onOpen }: { k: WatchTrackerItem; onOpen: () => void }) {
  const dv = deltaView(k.score_delta)
  const shown = shownPrice(k)
  return (
    <tr className="gs-row" data-testid={`simple-${k.symbol}`} onClick={onOpen}>
      <th scope="row">
        <button type="button" className="gs-open" onClick={onOpen} aria-haspopup="dialog">
          {k.symbol}
        </button>
        {k.name && <div className="gs-sub">{k.name}</div>}
      </th>
      <td>
        {k.held_since ? (
          <>
            <b>Day {k.held_day}</b>
            <div className="gs-sub">{fmtBoughtOn(k.held_since)}</div>
          </>
        ) : (
          <span className="dim">Not known</span>
        )}
      </td>
      <td className="num">{k.quantity != null ? k.quantity.toLocaleString('en-IN') : '—'}</td>
      <td className="num">{fmtPrice(k.buy_price)}</td>
      <td className="num">
        {fmtNowPrice(shown.price)}
        {shown.from && <div className="gs-sub">Groww, {fmtDayMonth(shown.from)}</div>}
      </td>
      <td className="num">{shown.value != null ? fmtRupees(shown.value) : '—'}</td>
      <td className={`num ${signClass(shown.profit)}`}>
        {shown.profit != null ? (
          <>
            {fmtMoney(shown.profit)} <span className="gs-sub-inline">{fmtPct(shown.pct)}</span>
          </>
        ) : (
          '—'
        )}
      </td>
      <td className="num">
        {k.score_today != null ? (
          <>
            <b>{scoreText(k.score_today)}</b> <span className={dv.tone}>{dv.arrow}</span>
          </>
        ) : (
          <span className="dim">—</span>
        )}
      </td>
      <td>{k.brain_review?.word ?? <span className="dim">—</span>}</td>
      <td>
        <span
          className={`gs-do ${k.action && !noPrice(k) ? (ACTION_TONE[k.action.kind] ?? '') : 'dim'}`}
          title={noPrice(k) ? undefined : k.action?.reason}
        >
          {doText(k)}
        </span>
      </td>
    </tr>
  )
}

const QUANTITIES: [keyof GrowwDetails, string][] = [
  ['quantity', 'Shares held'],
  ['demat_free_quantity', 'Free to sell'],
  ['t1_quantity', 'Bought, not yet delivered'],
  ['pledge_quantity', 'Pledged'],
  ['repledge_quantity', 'Re-pledged'],
  ['demat_locked_quantity', 'Locked in demat'],
  ['groww_locked_quantity', 'Locked by Groww'],
  ['active_demat_transfer_quantity', 'Being transferred'],
  ['corporate_action_additional_quantity', 'Added by bonus or split'],
]

/** What Groww itself says. A zero in a special group (pledged, locked…) is left out to keep it short. */
function FromGroww({ d }: { d: GrowwDetails }) {
  const shown = QUANTITIES.filter(([key], i) => d[key] != null && (i < 2 || Number(d[key]) !== 0))
  return (
    <div data-testid="from-groww">
      <h4 className="gs-pop-h">From Groww</h4>
      <p className="tmn-small">
        {d.symbol} · ISIN {d.isin}
        {d.exchanges.length ? ` · ${d.exchanges.join(', ')}` : ''} · average {fmtPrice(d.average_price)}
      </p>
      <dl className="gs-facts">
        {shown.map(([key, label]) => (
          <div key={key}>
            <dt>{label}</dt>
            <dd>{Number(d[key]).toLocaleString('en-IN')}</dd>
          </div>
        ))}
      </dl>
      <p className="tmn-small">
        <b>Trades saved since 4 Dec 2026:</b> {d.trades.length ? '' : 'none for this stock'}
      </p>
      {d.trades.map((t, i) => (
        <div key={`${t.at}-${i}`} className="tmn-small">
          {t.side === 'BUY' ? 'Bought' : 'Sold'} {t.quantity} at {fmtPrice(t.price)} · {fmtBoughtOn(t.at.slice(0, 10))}{' '}
          {t.at.slice(11, 16)}
        </div>
      ))}
    </div>
  )
}

/** One holding's details, opened by clicking its row. Closes with the button, Escape or a click outside. */
export function HoldingPopup({ k, onClose }: { k: WatchTrackerItem; onClose: () => void }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])
  const paid = k.buy_price
  const review = k.brain_review
  const facts: [string, string][] = [
    ['Shares', k.quantity != null ? k.quantity.toLocaleString('en-IN') : '—'],
    ['Avg buy', fmtPrice(paid)],
    ['Now', fmtNowPrice(shownPrice(k).price)],
    ['Profit', shownPrice(k).profit != null ? `${fmtMoney(shownPrice(k).profit)} (${fmtPct(shownPrice(k).pct)})` : '—'],
    ['Bought on', k.held_since ? fmtBoughtOn(k.held_since) : 'Not known'],
    ['Day held', k.held_since ? `Day ${k.held_day} (market days)` : 'Not known'],
    ['Our score', k.score_today != null ? scoreText(k.score_today) : (noScoreText(k) ?? '—')],
    [`Stop (${stopText()})`, paid ? fmtPrice(paid * (1 - plan().stopPct / 100)) : '—'],
    [`Sell half (${halfText()})`, paid ? fmtPrice(halfOutPrice(paid)) : '—'],
    [`Target (${targetText()})`, paid ? fmtPrice(paid * (1 + plan().targetPct / 100)) : '—'],
  ]
  return (
    <div className="gs-back" onClick={onClose}>
      <div
        className="gs-pop"
        role="dialog"
        aria-modal="true"
        aria-label={`${k.symbol} details`}
        data-testid="holding-popup"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="gs-pop-head">
          <div>
            <h3>{k.symbol}</h3>
            {k.name && <div className="gs-sub">{k.name}</div>}
          </div>
          <button type="button" className="gt-ghost" onClick={onClose} autoFocus>
            Close
          </button>
        </div>
        <p>
          <b>What to do: {doText(k)}</b>
          {!noPrice(k) && k.action?.reason && <span className="gs-sub"> · {k.action.reason}</span>}
        </p>
        <dl className="gs-facts">
          {facts.map(([label, value]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
        <p className="tmn-small">
          <b>Brain: {review?.word ?? 'No view yet'}</b>
          {review?.reasons?.[0] ? ` · ${review.reasons[0]}` : ''}
        </p>
        {k.groww_details && <FromGroww d={k.groww_details} />}
        <p className="tmn-small">
          Full stock page: <StockLink symbol={k.symbol} withScore={false} />
        </p>
      </div>
    </div>
  )
}

/** Invested, current value, today and total profit, as Groww shows them. Value and total profit use one closing
 *  price (the server's totals), so value = invested + profit; a stock without that price is named below. */
function Totals({ data, held }: { data: WatchTracker; held: WatchTrackerItem[] }) {
  const t = data.totals
  const priced = t?.value != null
  // No price of the app's own at all: total what the Groww report gives, and say so.
  const shown = held.map(shownPrice)
  const fromReport = !priced && shown.length > 0 && shown.every((s) => s.value != null && s.from)
  const day = portfolioSummary(held)
  const paid = held.reduce((sum, k) => sum + (k.invested ?? 0), 0)
  const reportValue = fromReport ? shown.reduce((sum, s) => sum + (s.value ?? 0), 0) : null
  const reportProfit = fromReport ? shown.reduce((sum, s) => sum + (s.profit ?? 0), 0) : null
  const cards: { label: string; value: string; tone?: string; small?: string }[] = [
    { label: 'Invested', value: fmtRupees(priced ? t.invested : paid || null) },
    { label: 'Current value', value: priced ? fmtRupees(t.value) : reportValue != null ? fmtRupees(reportValue) : '—' },
    {
      label: 'Today',
      value: day ? fmtMoney(day.dayReturn) : '—',
      tone: day ? signClass(day.dayReturn) : '',
      small: day ? fmtPct(day.dayReturnPct, 2) : undefined,
    },
    {
      label: 'Total profit',
      value: priced ? fmtMoney(t.pnl) : reportProfit != null ? fmtMoney(reportProfit) : '—',
      tone: priced ? signClass(t.pnl) : signClass(reportProfit),
      small: priced ? fmtPct(t.pnl_pct, 2) : reportProfit != null && paid ? fmtPct((reportProfit / paid) * 100, 2) : undefined,
    },
  ]
  return (
    <section aria-label="Your Groww stocks in total" data-testid="groww-totals">
      <div className="gt-rep-cards">
        {cards.map((c) => (
          <div key={c.label} className="gt-rep-card">
            <div className="gt-sum-l">{c.label}</div>
            <div className={`gt-sum-v num ${c.tone ?? ''}`}>
              {c.value} {c.small && <small>({c.small})</small>}
            </div>
          </div>
        ))}
      </div>
      {fromReport ? (
        <p className="tm-dim tmn-small">
          Valued from your Groww report, close of {fmtDayMonth(shown[0]?.from)}. The app has no newer price here.
        </p>
      ) : (
        t && <p className="tm-dim tmn-small">{totalsNote(t)}</p>
      )}
    </section>
  )
}

const COLUMNS = [
  { key: 'stock', label: 'Stock', num: false },
  { key: 'day', label: 'Day held', num: false },
  { key: 'shares', label: 'Shares', num: true },
  { key: 'buy', label: 'Avg buy', num: true },
  { key: 'now', label: 'Now', num: true },
  { key: 'value', label: 'Value', num: true },
  { key: 'profit', label: 'Profit', num: true },
  { key: 'score', label: 'Our score', num: true },
  { key: 'brain', label: 'Brain', num: false },
  { key: 'do', label: 'What to do', num: false },
] as const
type SortKey = (typeof COLUMNS)[number]['key']
export type Sort = { key: SortKey; dir: 'asc' | 'desc' } | null

const sortValue: Record<SortKey, (k: WatchTrackerItem) => string | number | null> = {
  stock: (k) => k.symbol,
  day: (k) => k.held_day ?? null,
  shares: (k) => k.quantity,
  buy: (k) => k.buy_price,
  now: (k) => shownPrice(k).price,
  value: (k) => shownPrice(k).value,
  profit: (k) => shownPrice(k).profit,
  score: (k) => k.score_today,
  brain: (k) => k.brain_review?.word ?? null,
  do: (k) => doText(k),
}

/** Rows in the chosen order; a row with nothing in that column stays at the bottom either way. */
export function sortRows(rows: WatchTrackerItem[], sort: Sort): WatchTrackerItem[] {
  if (!sort) return rows
  const get = sortValue[sort.key]
  const flip = sort.dir === 'asc' ? 1 : -1
  return [...rows].sort((a, b) => {
    const x = get(a)
    const y = get(b)
    if (x == null || y == null) return x == null ? (y == null ? 0 : 1) : -1
    return flip * (typeof x === 'number' && typeof y === 'number' ? x - y : String(x).localeCompare(String(y)))
  })
}

/** First click: names A to Z, numbers biggest first. Click again to reverse. */
export const nextSort = (old: Sort, key: SortKey, num: boolean): Sort =>
  old?.key === key ? { key, dir: old.dir === 'asc' ? 'desc' : 'asc' } : { key, dir: num || key === 'day' ? 'desc' : 'asc' }

export function GrowwHoldingsSimple({ data }: { data: WatchTracker }) {
  const held = data.items.filter((k) => !isNotHeld(k) && (k.quantity ?? 0) > 0)
  const [picked, setPicked] = useState<string | null>(null)
  const [sort, setSort] = useState<Sort>(null)
  const open = held.find((k) => k.symbol === picked)
  return (
    <div className="gs" data-testid="groww-simple">
      {data.groww && <GrowwSyncStrip groww={data.groww} priceDate={data.as_of} />}
      {held.length === 0 ? (
        <p className="tm-dim" data-testid="groww-simple-empty">
          No Groww holdings yet. Press Refresh to bring them in.
        </p>
      ) : (
        <>
        <Totals data={data} held={held} />
        <div className="gs-wrap" role="region" aria-label="Your Groww holdings" tabIndex={0}>
          <table className="gs-table">
            <thead>
              <tr>
                {COLUMNS.map((c) => (
                  <th
                    key={c.key}
                    scope="col"
                    className={c.num ? 'num' : undefined}
                    aria-sort={sort?.key === c.key ? (sort.dir === 'asc' ? 'ascending' : 'descending') : 'none'}
                  >
                    <button type="button" className="gs-sort" onClick={() => setSort(nextSort(sort, c.key, c.num))}>
                      {c.label}
                      <span aria-hidden="true">{sort?.key === c.key ? (sort.dir === 'asc' ? ' ▲' : ' ▼') : ' ↕'}</span>
                    </button>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {sortRows(held, sort).map((k) => (
                <Row key={k.symbol} k={k} onOpen={() => setPicked(k.symbol)} />
              ))}
            </tbody>
          </table>
        </div>
        </>
      )}
      <p className="tm-dim tmn-small">Click a stock for its details. You place orders in Groww; nothing here buys or sells.</p>
      {open && <HoldingPopup k={open} onClose={() => setPicked(null)} />}
    </div>
  )
}
