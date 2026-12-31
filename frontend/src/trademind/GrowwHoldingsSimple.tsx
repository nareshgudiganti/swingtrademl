// The Groww Tracker for the Groww owner (#715, owner decision 5 Dec): your Groww holdings and what the app thinks
// about each one, a popup for details, and a Reports tab beside it. Trade activity, import, reconciliation and sold
// records are switched off (their code stays). Read only: you act in Groww; nothing here places an order.

import { researchLabel } from './growwResearch'
import { useEffect, useState } from 'react'

import type { WatchTracker, WatchTrackerItem } from '../api/types'
import { GrowwSyncStrip } from './GrowwSyncStrip'
import StockLink from './StockLink'
import { halfOutPrice, halfText, plan, stopText, targetText } from './tradingRules'
import {
  actionText,
  deltaView,
  fmtBoughtOn,
  fmtMoney,
  fmtNowPrice,
  fmtPct,
  fmtPrice,
  isNotHeld,
  typedIn,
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

/** What to do: the app's action word, or why there is none. */
export function doText(k: WatchTrackerItem): string {
  if (k.action) return actionText(k.action)
  return noScoreText(k) ?? '—'
}

const ACTION_TONE: Record<string, string> = { sell_all: 'neg', sell_half: 'pos', watch: 'warn' }

function Row({ k, onOpen }: { k: WatchTrackerItem; onOpen: () => void }) {
  const dv = deltaView(k.score_delta)
  return (
    <tr className="gs-row" data-testid={`simple-${k.symbol}`} onClick={onOpen}>
      <th scope="row">
        <button type="button" className="gs-open" onClick={onOpen} aria-haspopup="dialog">
          {k.symbol}
        </button>
        {k.name && <div className="gs-sub">{k.name}</div>}
        {typedIn(k) && <div className="gs-sub">Typed in by you, not from Groww</div>}
        {researchLabel(k) && <div className="gs-sub">{researchLabel(k)}</div>}
      </th>
      <td className="num">{k.quantity != null ? k.quantity.toLocaleString('en-IN') : '—'}</td>
      <td className="num">{fmtPrice(k.buy_price)}</td>
      <td className="num">{fmtNowPrice(k.last_price)}</td>
      <td className={`num ${signClass(k.profit_amount)}`}>
        {k.profit_amount != null ? (
          <>
            {fmtMoney(k.profit_amount)} <span className="gs-sub-inline">{fmtPct(k.return_pct)}</span>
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
        <span className={`gs-do ${k.action ? (ACTION_TONE[k.action.kind] ?? '') : 'dim'}`} title={k.action?.reason}>
          {doText(k)}
        </span>
      </td>
    </tr>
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
    ['Now', fmtNowPrice(k.last_price)],
    ['Profit', k.profit_amount != null ? `${fmtMoney(k.profit_amount)} (${fmtPct(k.return_pct)})` : '—'],
    ['Bought on', k.buy_date_known === false ? 'Not known' : fmtBoughtOn(k.bought_on)],
    ['Our score', k.score_today != null ? scoreText(k.score_today) : (noScoreText(k) ?? '—')],
    [`Plan stop (${stopText()})`, paid ? fmtPrice(paid * (1 - plan().stopPct / 100)) : '—'],
    [`Sell half (${halfText()})`, paid ? fmtPrice(halfOutPrice(paid)) : '—'],
    [`Plan target (${targetText()})`, paid ? fmtPrice(paid * (1 + plan().targetPct / 100)) : '—'],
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
        {researchLabel(k) && <p className="tmn-small">{researchLabel(k)}</p>}
        <p>
          <b>What to do: {doText(k)}</b>
          {k.action?.reason && <span className="gs-sub"> · {k.action.reason}</span>}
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
        <p className="tmn-small">
          Full stock page: <StockLink symbol={k.symbol} withScore={false} />
        </p>
      </div>
    </div>
  )
}

export function GrowwHoldingsSimple({ data }: { data: WatchTracker }) {
  const held = data.items.filter((k) => !isNotHeld(k) && (k.quantity ?? 0) > 0)
  const [picked, setPicked] = useState<string | null>(null)
  const open = held.find((k) => k.symbol === picked)
  return (
    <div className="gs" data-testid="groww-simple">
      {data.groww && <GrowwSyncStrip groww={data.groww} priceDate={data.as_of} />}
      {held.length === 0 ? (
        <p className="tm-dim" data-testid="groww-simple-empty">
          No Groww holdings yet. Press Refresh to bring them in.
        </p>
      ) : (
        <div className="gs-wrap" role="region" aria-label="Your Groww holdings" tabIndex={0}>
          <table className="gs-table">
            <thead>
              <tr>
                <th scope="col">Stock</th>
                <th scope="col" className="num">Shares</th>
                <th scope="col" className="num">Avg buy</th>
                <th scope="col" className="num">Now</th>
                <th scope="col" className="num">Profit</th>
                <th scope="col" className="num">Our score</th>
                <th scope="col">Brain</th>
                <th scope="col">What to do</th>
              </tr>
            </thead>
            <tbody>
              {held.map((k) => (
                <Row key={k.symbol} k={k} onOpen={() => setPicked(k.symbol)} />
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="tm-dim tmn-small">Click a stock for its details. You place orders in Groww; nothing here buys or sells.</p>
      {open && <HoldingPopup k={open} onClose={() => setPicked(null)} />}
    </div>
  )
}
