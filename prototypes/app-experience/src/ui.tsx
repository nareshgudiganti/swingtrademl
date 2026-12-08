// Shared pieces for every prototype screen. Class names come from the real app's design system
// (frontend/src/trademind/trademind.css + newlook.css); proto.css adds only what the prototype needs.

import { createContext, useContext, useId, useState, type ReactNode } from 'react'

import { SCORE_HINT, scorePoints } from '../../../frontend/src/trademind/scoreText'
import { security } from './intel/select'
import type { DailyIntel, HoldingWord, IdeaWord, Role } from './intel/types'

// ------------------------------------------------------------------ app state --

export interface Proto {
  role: Role
  asOf: string
  path: string
  go: (path: string) => void
  watch: Set<number>
  toggleWatch: (id: number) => void
}

export const ProtoCtx = createContext<Proto | null>(null)
export const useProto = () => useContext(ProtoCtx)!

// ------------------------------------------------------------------ formatting --

export const inr = (n: number, d = 0) =>
  `₹${n.toLocaleString('en-IN', { minimumFractionDigits: d, maximumFractionDigits: d })}`
export const pct = (n: number | null, d = 1) => (n === null ? '—' : `${n > 0 ? '+' : ''}${n.toFixed(d)}%`)
export const tone = (n: number | null) => (n === null || n === 0 ? 'tm-dim' : n > 0 ? 'tm-pos' : 'tm-neg')
export const day = (d: string) =>
  new Date(`${d}T00:00:00Z`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', timeZone: 'UTC' })

// ------------------------------------------------------------------ words and chips --

const IDEA_PLAIN: Record<IdeaWord, string> = { TRADE: 'Trade', WATCH: 'Watch', WAIT: 'Wait', AVOID: 'Avoid' }
const HOLD_TAG: Record<HoldingWord, string> = { HOLD: 'green', MONITOR: 'amber', REDUCE: 'blue', EXIT: 'red' }

export function Word({ w }: { w: IdeaWord | null }) {
  if (!w) return <span className="tm-tag">No score</span>
  return <span className={`tm-pill tm-pill-${w.toLowerCase()}`}>{IDEA_PLAIN[w]}</span>
}

export function HoldWord({ w }: { w: HoldingWord | null }) {
  if (!w) return <span className="tm-tag">Closed</span>
  return <span className={`tm-tag tm-tag-${HOLD_TAG[w]}`}>{w[0] + w.slice(1).toLowerCase()}</span>
}

export function Score({ row }: { row: DailyIntel }) {
  const p = scorePoints(row.score)
  if (p === null) return <span className="tm-dim" title={row.no_score_reason ?? ''}>—</span>
  return (
    <span title={SCORE_HINT}>
      <strong>{p}</strong> <span className="tm-faint">· rank {row.rank} of {row.of}</span>
    </span>
  )
}

/** Small chip per input that is missing or old on this session (prices, results, news). */
export function DataChips({ row }: { row: DailyIntel }) {
  if (row.missing.length === 0) return <span className="pm-chip pm-chip-ok">Data up to date</span>
  const text: Record<string, string> = { prices: 'Price is old', fundamentals: 'No company results', news: 'No news today' }
  return (
    <>
      {row.missing.map((m) => (
        <span key={m} className="pm-chip pm-chip-warn" title={`Missing on ${day(row.session)}`}>
          {text[m]}
        </span>
      ))}
    </>
  )
}

export function StockLink({ id, children }: { id: number; children?: ReactNode }) {
  const { go } = useProto()
  const s = security(id)
  return (
    <a
      href={`#/stock/${id}`}
      className="pm-stock"
      onClick={(e) => {
        e.preventDefault()
        go(`/stock/${id}`)
      }}
    >
      <span className="tm-stock-logo pm-logo">{s.symbol.slice(0, 2)}</span>
      <span>
        <strong>{children ?? s.symbol}</strong>
        <span className="pm-sub">{s.name}</span>
      </span>
    </a>
  )
}

export function Nav({ to, children, className }: { to: string; children: ReactNode; className?: string }) {
  const { go } = useProto()
  return (
    <a
      href={`#${to}`}
      className={className ?? 'tm-link'}
      onClick={(e) => {
        e.preventDefault()
        go(to)
      }}
    >
      {children}
    </a>
  )
}

// ------------------------------------------------------------------ layout --

export function Card({ title, sub, action, children, className }: { title?: ReactNode; sub?: ReactNode; action?: ReactNode; children?: ReactNode; className?: string }) {
  return (
    <section className={`tm-card pm-card ${className ?? ''}`}>
      {(title || action) && (
        <header className="tm-card-head">
          <div>
            {title && <h3 className="tm-card-title">{title}</h3>}
            {sub && <div className="tm-card-sub">{sub}</div>}
          </div>
          {action}
        </header>
      )}
      {children}
    </section>
  )
}

export function Tile({ label, value, note, toneClass }: { label: string; value: ReactNode; note?: ReactNode; toneClass?: string }) {
  return (
    <div className="tmn-tile pm-tile">
      <div className={`tmn-tile-n ${toneClass ?? ''}`}>{value}</div>
      <div className="tmn-tile-label">{label}</div>
      {note && <div className="pm-sub">{note}</div>}
    </div>
  )
}

export function Headline({ children, sub }: { children: ReactNode; sub?: ReactNode }) {
  return (
    <div className="pm-headline">
      <h2>{children}</h2>
      {sub && <p className="tm-dim">{sub}</p>}
    </div>
  )
}

/** The empty state: say what is missing and why, never invent a number. */
export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="pm-empty" data-state="empty">
      <strong>{title}</strong>
      {children && <p className="tm-dim">{children}</p>}
    </div>
  )
}

export function Locked({ why }: { why: string }) {
  return (
    <Card title="Not available for this account">
      <p className="tm-dim">{why}</p>
      <p className="pm-sub">Switch the role at the top to see what another account sees.</p>
    </Card>
  )
}

export function Provenance({ row, show }: { row: DailyIntel; show: boolean }) {
  if (!show) return <span className="pm-sub">Made by the brain&apos;s model for this horizon.</span>
  return (
    <span className="pm-sub">
      Model <code>{row.model_id}</code> · data snapshot <code>{row.snapshot_id}</code> · prices to {day(row.freshness.prices_as_of ?? row.session)}
    </span>
  )
}

// ------------------------------------------------------------------ chart --

/** One series, 2px line, hover crosshair + tooltip. The table beside each chart carries the same numbers. */
export function LineChart({
  points,
  format,
  label,
  height = 140,
  domain,
}: {
  points: { x: string; y: number | null }[]
  format: (n: number) => string
  label: string
  height?: number
  domain?: [number, number]
}) {
  const [hover, setHover] = useState<number | null>(null)
  const clip = useId()
  const ys = points.map((p) => p.y).filter((y): y is number => y !== null)
  if (ys.length === 0) return <Empty title="Nothing to draw yet" />
  const W = 560
  const H = height
  const pad = { l: 44, r: 12, t: 10, b: 22 }
  let [lo, hi] = domain ?? [Math.min(...ys), Math.max(...ys)]
  if (hi === lo) { hi += 1; lo -= 1 }
  const x = (i: number) => pad.l + (i * (W - pad.l - pad.r)) / Math.max(1, points.length - 1)
  const y = (v: number) => pad.t + (1 - (v - lo) / (hi - lo)) * (H - pad.t - pad.b)
  const segs: string[] = []
  let pen = false
  points.forEach((p, i) => {
    if (p.y === null) { pen = false; return }
    segs.push(`${pen ? 'L' : 'M'}${x(i).toFixed(1)},${y(p.y).toFixed(1)}`)
    pen = true
  })
  const h = hover === null ? null : points[hover]!
  return (
    <figure className="pm-chart" aria-label={label}>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label} onMouseLeave={() => setHover(null)}>
        <defs>
          <clipPath id={clip}>
            <rect x={pad.l} y={0} width={W - pad.l - pad.r} height={H} />
          </clipPath>
        </defs>
        {[lo, (lo + hi) / 2, hi].map((v) => (
          <g key={v}>
            <line x1={pad.l} x2={W - pad.r} y1={y(v)} y2={y(v)} className="pm-grid" />
            <text x={pad.l - 6} y={y(v) + 4} textAnchor="end" className="pm-axis">{format(v)}</text>
          </g>
        ))}
        {points.map((p, i) => (i === 0 || i === points.length - 1 ? (
          <text key={p.x} x={x(i)} y={H - 6} textAnchor={i === 0 ? 'start' : 'end'} className="pm-axis">{day(p.x)}</text>
        ) : null))}
        <path d={segs.join(' ')} className="pm-line" clipPath={`url(#${clip})`} />
        {h && h.y !== null && (
          <>
            <line x1={x(hover!)} x2={x(hover!)} y1={pad.t} y2={H - pad.b} className="pm-cross" />
            <circle cx={x(hover!)} cy={y(h.y)} r={4.5} className="pm-dot" />
          </>
        )}
        {points.map((p, i) => (
          <rect
            key={p.x}
            x={x(i) - (W - pad.l - pad.r) / points.length / 2}
            y={0}
            width={(W - pad.l - pad.r) / points.length}
            height={H}
            fill="transparent"
            onMouseEnter={() => setHover(i)}
          />
        ))}
      </svg>
      <figcaption className="pm-tip" aria-live="polite">
        {h ? (
          <>
            <strong>{day(h.x)}</strong> · {h.y === null ? 'no value' : format(h.y)}
          </>
        ) : (
          <span className="tm-faint">Hover the line for a day&apos;s value.</span>
        )}
      </figcaption>
    </figure>
  )
}
