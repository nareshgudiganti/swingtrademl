// The Groww Tracker for the Groww owner (#715, owner decision 5 Dec): your Groww holdings and what the app thinks
// about each one. Nothing else. Trade activity, import, reports, reconciliation and sold records are switched off
// (their code stays). Read only: you act in Groww; nothing here places an order.

import type { WatchTracker, WatchTrackerItem } from '../api/types'
import { GrowwSyncStrip } from './GrowwSyncStrip'
import StockLink from './StockLink'
import {
  actionText,
  deltaView,
  fmtMoney,
  fmtNowPrice,
  fmtPct,
  fmtPrice,
  isNotHeld,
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

function Row({ k }: { k: WatchTrackerItem }) {
  const dv = deltaView(k.score_delta)
  return (
    <tr data-testid={`simple-${k.symbol}`}>
      <th scope="row">
        <StockLink symbol={k.symbol} withScore={false} />
        {k.name && <div className="gs-sub">{k.name}</div>}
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

export function GrowwHoldingsSimple({ data }: { data: WatchTracker }) {
  const held = data.items.filter((k) => !isNotHeld(k) && (k.quantity ?? 0) > 0)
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
                <Row key={k.symbol} k={k} />
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="tm-dim tmn-small">You place orders in Groww. Nothing here buys or sells.</p>
    </div>
  )
}
