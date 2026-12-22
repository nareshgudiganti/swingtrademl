// The glowing area chart. Kept in its own file so the chart library (recharts) loads only with the screens that
// draw a chart, not with every TradeMind screen (ui.tsx is shared by all of them).
import { useId, type ReactNode } from 'react'
import { Area, AreaChart, CartesianGrid, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'

import { MISSING_DAY_NOTE } from './chartSessions'
import type { Point } from './types'
import { inr } from './ui'

// ------------------------------------------------------------- area chart --

export function GlowArea({
  data,
  color = '#2ee68a',
  height = 140,
  axes = false,
  domain,
  formatter = (v: number) => inr(v, 0),
  extra,
}: {
  data: (Point | Record<string, unknown>)[]
  color?: string
  height?: number
  axes?: boolean
  domain?: [number | 'auto' | 'dataMin' | 'dataMax', number | 'auto' | 'dataMin' | 'dataMax']
  formatter?: (v: number) => string
  extra?: ReactNode
}) {
  const id = useId().replace(/:/g, '')
  // Trading days with no price on file (chartSessions.ts) are marked, never filled in.
  const missing = data.filter((p) => (p as { missing?: boolean }).missing === true)
  return (
    <>
    <div className="tm-chart tm-chart-glow" style={{ height, color }}>
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={data} margin={{ top: 6, right: axes ? 4 : 0, left: axes ? -8 : 0, bottom: 0 }}>
          <defs>
            <linearGradient id={`ga${id}`} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={color} stopOpacity={0.45} />
              <stop offset="100%" stopColor={color} stopOpacity={0} />
            </linearGradient>
          </defs>
          {axes && <CartesianGrid vertical={false} />}
          <XAxis dataKey="t" hide={!axes} tickLine={false} axisLine={false} interval={0} />
          <YAxis
            hide={!axes}
            domain={domain ?? ['dataMin', 'dataMax']}
            tickLine={false}
            axisLine={false}
            width={48}
            tickFormatter={(v: number) => formatter(v)}
          />
          <Tooltip
            cursor={{ stroke: 'rgba(160,140,255,0.35)' }}
            content={({ active, payload }) =>
              active && payload?.length && payload[0]?.value != null ? (
                <div className="tm-tooltip">{formatter(Number(payload[0]?.value))}</div>
              ) : null
            }
          />
          {extra}
          {missing.map((m, i) => (
            <ReferenceLine key={`miss${i}`} x={(m as { t: string }).t} stroke="#ffb020" strokeDasharray="3 3" data-testid="missing-day" />
          ))}
          <Area type="monotone" dataKey="v" stroke={color} strokeWidth={2} fill={`url(#ga${id})`} dot={false} isAnimationActive={false} />
        </AreaChart>
      </ResponsiveContainer>
    </div>
    {missing.length > 0 && <div className="sp-small" data-testid="missing-day-note">{MISSING_DAY_NOTE}</div>}
    </>
  )
}

