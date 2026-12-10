// Pieces of the Open positions screen: the stop / half-profit / target progress bar, the "Act today" strip and the detail panel.
// Display only. Selling and "buy more" go through the same calls PaperPositions already makes.
import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'

import type { DetailedPosition } from '../../api/types'
import ScoreTrail from '../ScoreTrail'
import { inr, signed, toneClass } from '../ui'
import { plan } from '../tradingRules'
import { priceUnavailableText } from '../../lib/priceUnavailable'
import {
  NO_PRICE_LEVEL,
  barPercent,
  levelFor,
  levelFromState,
  levelSetOf,
  levels,
  priceAt,
  type Level,
  type LevelSet,
} from './positionLevels'
import '../newlook-w4.css'

export const retPct = (p: DetailedPosition) => (p.unrealized_pnl_pct ?? 0) * 100
/** False when the server says nobody has priced the position, or sends no price or return (an older server sends no flag: priced). */
export const hasPrice = (p: DetailedPosition) =>
  p.has_price !== false && p.current_price != null && p.unrealized_pnl_pct != null
/** The return as text, or "Price unavailable" (with the last price time when known): a position nobody has priced is
 *  never shown as exactly flat (#486, #281). */
export const returnText = (p: DetailedPosition) => (hasPrice(p) ? signed(retPct(p)) : priceUnavailableText(p.price_as_of))
/** The price as ₹ text, or "Price unavailable". */
export const priceText = (p: DetailedPosition) =>
  hasPrice(p) ? `₹${inr(p.current_price ?? 0)}` : priceUnavailableText(p.price_as_of)
/** The position's state. C4: the server judges it against the position's OWN stored stop and target
 *  (`position_state`); only an older server, which sends none, falls back to the plan percentages. */
export const levelOf = (p: DetailedPosition): Level => {
  if (!hasPrice(p)) return NO_PRICE_LEVEL
  return p.position_state ? levelFromState(p.position_state, retPct(p)) : levelFor(retPct(p), p.suggestion === 'WATCH')
}

/** The lines this position is judged against: its own stored ones when the server sent them, else the plan's. */
export const levelsOf = (p: DetailedPosition): LevelSet => (p.position_state ? levelSetOf(p.position_state) : levels())

const pctText = (n: number) => `${n < 0 ? '−' : '+'}${Number(Math.abs(n).toFixed(1))}%`

const rupee = (n: number, d = 2) => `${n < 0 ? '−' : ''}₹${inr(Math.abs(n), d)}`

export function LevelTag({ level }: { level: Level }) {
  return <span className={`op-tag op-tag-${level.tone}`}>{level.tag}</span>
}

/** One bar from the stop to the target, with a dot where the stock is now. */
export function PositionBar({ pct, big, lv }: { pct: number; big?: boolean; lv?: LevelSet }) {
  const { stop: STOP_PCT, half: HALF_PCT, target: TARGET_PCT } = lv ?? levels()
  const mark = (v: number) => `${barPercent(v, { stop: STOP_PCT, target: TARGET_PCT })}%`
  return (
    <div
      className={`op-bar ${big ? 'op-bar-big' : ''}`}
      role="img"
      aria-label={`Return ${signed(pct)}. Stop at ${pctText(STOP_PCT)}, ${HALF_PCT === null ? '' : `half-profit at ${pctText(HALF_PCT)}, `}target at ${pctText(TARGET_PCT)}.`}
    >
      <div className="op-bar-track">
        <span className="op-dot" style={{ left: mark(pct) }} />
      </div>
      <div className="op-bar-ticks">
        <span style={{ left: mark(STOP_PCT) }}>{pctText(STOP_PCT)}{big && <em>Stop</em>}</span>
        {STOP_PCT < 0 && <span style={{ left: mark(0) }}>0%{big && <em>Entry</em>}</span>}
        {HALF_PCT !== null && <span style={{ left: mark(HALF_PCT) }}>{pctText(HALF_PCT)}{big && <em>Half sell</em>}</span>}
        <span style={{ left: mark(TARGET_PCT) }}>{pctText(TARGET_PCT)}{big && <em>Target{lv ? '' : ` · ${plan().days}-day plan`}</em>}</span>
      </div>
    </div>
  )
}

export function ActToday({ rows, onPick }: { rows: DetailedPosition[]; onPick: (id: number) => void }) {
  const items = rows.filter((p) => levelOf(p).act)
  return (
    <section className="op-act" aria-label="Act today">
      <div className="op-act-intro">
        <b>Act today</b>
        <span className="op-count">
          {items.length} {items.length === 1 ? 'stock' : 'stocks'}
        </span>
        <p className="tm-dim">Positions near a key level or needing action.</p>
      </div>
      {items.length === 0 ? (
        <p className="tm-dim op-act-none">Nothing needs action today. Every position is between its stop and its half-profit mark.</p>
      ) : (
        <div className="op-act-cards">
          {items.map((p) => {
            const l = levelOf(p)
            return (
              <button key={p.id} type="button" className={`op-act-card op-tone-${l.tone}`} onClick={() => onPick(p.id)}>
                <b>
                  {p.symbol} — {l.title}
                </b>
                <span className={`op-act-pct ${toneClass(p.unrealized_pnl ?? 0)}`}>{returnText(p)}</span>
                <span>{l.advice}</span>
              </button>
            )
          })}
        </div>
      )}
    </section>
  )
}

export function DetailPanel({
  p,
  trailOpen,
  onTrail,
  onClose,
  children,
}: {
  p: DetailedPosition
  trailOpen: boolean
  onTrail: () => void
  /** Hides the panel so the table shows the full page. */
  onClose?: () => void
  /** Buy more / sell controls, supplied by the page. */
  children: ReactNode
}) {
  const l = levelOf(p)
  const lv = levelsOf(p)
  const ps = p.position_state
  const half = lv.half === null ? null : priceAt(p.entry_price, lv.half)
  const target = ps?.target_price ?? priceAt(p.entry_price, lv.target)
  const stop = ps?.stop_price ?? priceAt(p.entry_price, lv.stop)
  const planStop = ps?.stop_basis === 'plan'
  const planTarget = !ps || ps.target_basis === 'plan'
  return (
    <aside className="op-panel" aria-label={`${p.symbol} detail`}>
      <div className="op-panel-head">
        <div>
          <b className="op-panel-name">{p.name ?? p.symbol}</b> <span className="tm-dim">({p.symbol})</span>
        </div>
        <span className="tm-flex" style={{ gap: '0.5rem', alignItems: 'center' }}>
          <LevelTag level={l} />
          {onClose && (
            <button type="button" className="op-panel-close" onClick={onClose} aria-label="Close panel">
              ✕
            </button>
          )}
        </span>
      </div>
      <div className="tm-dim">Current return</div>
      <div className={`op-panel-ret ${toneClass(p.unrealized_pnl ?? 0)}`}>
        {hasPrice(p) ? (
          <>
            {signed(retPct(p))} <small>({rupee(p.unrealized_pnl ?? 0, 0)})</small>
          </>
        ) : (
          returnText(p)
        )}
      </div>
      {hasPrice(p) && <PositionBar pct={retPct(p)} big lv={ps ? lv : undefined} />}
      <div className="op-levels">
        <dl>
          <dt>Entry price</dt>
          <dd>₹{inr(p.entry_price)}</dd>
          <dt>Current price</dt>
          <dd>{priceText(p)}</dd>
          <dt>Quantity</dt>
          <dd>{p.quantity}</dd>
          <dt>Invested</dt>
          <dd>₹{inr(p.invested, 0)}</dd>
        </dl>
        <dl>
          <dt>Stop loss</dt>
          <dd className="tm-neg">
            ₹{inr(stop)} ({pctText(lv.stop)}
            {planStop ? ', plan levels (no stop set)' : ''})
          </dd>
          {half !== null && lv.half !== null && (
            <>
              <dt>Half-profit</dt>
              <dd className="tm-pos">₹{inr(half)} ({pctText(lv.half)})</dd>
            </>
          )}
          <dt>Target</dt>
          <dd className="tm-pos">
            ₹{inr(target)} ({pctText(lv.target)}
            {planTarget ? `, ${plan().days}-day plan` : ''})
          </dd>
        </dl>
      </div>
      <p className={`op-suggest op-tone-${l.tone}`}>
        <b>Suggestion:</b> {l.advice}
        {p.suggestion_reason ? ` ${p.suggestion_reason}` : ''}
      </p>
      <div className="op-actions">
        <button type="button" className="tm-btn" onClick={onTrail} aria-expanded={trailOpen}>
          Score trail
        </button>
        <Link className="tm-btn" to={`/trademind/ai/${p.symbol}`}>
          AI analysis
        </Link>
        <Link className="tm-btn" to={`/trademind/stock/${p.symbol}`}>
          Stock page
        </Link>
      </div>
      {trailOpen && <ScoreTrail p={p} />}
      {children}
    </aside>
  )
}
