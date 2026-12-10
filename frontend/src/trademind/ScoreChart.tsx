// #390 item 4: one score chart per horizon. Two labelled lines (model score, Brain score) read from the stock
// intelligence detail. Display only. Missing days are gaps, never zeros. Tap or hover a day to read its numbers.
// The score is a ranking number out of 100, never a chance of profit (see scoreText.ts).

import { useState } from 'react'

import type { IntelBrainAssessment, IntelModel, IntelScore } from '../api/stockIntelligence'
import { expectedSessionsBetween } from './chartSessions'
import { scorePoints } from './scoreText'
import { holidays } from './tradingRules'
import './scoreChart.css'

export type ChartDay = {
  date: string
  model: number | null // 0-100 whole points
  brain: number | null
  modelId?: number
  brainId?: number
  modelName?: string
}

export type VersionBoundary = { date: string; label: string }

export type ChartData = {
  days: ChartDay[]
  boundaries: VersionBoundary[]
  hasBrain: boolean
  modelIds: number[]
  brainIds: number[]
}

const modelName = (m: IntelModel | undefined) =>
  m?.name ? (m.version ? `${m.name} ${m.version}` : m.name) : m?.version ?? 'unnamed model'

/** The server's NSE holiday list. When it is not loaded the weekday calendar is used alone (weekends are never
 *  trading days; a holiday would then show as a gap, which is the safe way round). */
function loadedHolidays(): readonly string[] {
  try {
    return holidays()
  } catch {
    return []
  }
}

/** Merge the two series by date (oldest first). Every expected trading day between the first and last saved date
 *  is a day on the chart: one with no value for a line is null, so that line breaks there (a gap, never a zero). */
export function buildChartData(
  modelRows: IntelScore[],
  brainRows: IntelBrainAssessment[] | undefined,
  holidayList: readonly string[] = loadedHolidays(),
): ChartData {
  const byDate = new Map<string, ChartDay>()
  const day = (date: string) => {
    let d = byDate.get(date)
    if (!d) byDate.set(date, (d = { date, model: null, brain: null }))
    return d
  }
  for (const r of modelRows) {
    const d = day(r.session_date)
    d.model = scorePoints(r.score)
    d.modelId = r.provenance?.id
    d.modelName = modelName(r.model)
  }
  for (const b of brainRows ?? []) {
    if (!b.session_date) continue
    const d = day(b.session_date)
    d.brain = scorePoints(b.score)
    d.brainId = b.provenance?.id
  }
  const saved = [...byDate.keys()].sort()
  if (saved.length > 1) {
    for (const d of expectedSessionsBetween(saved[0]!, saved[saved.length - 1]!, holidayList)) day(d)
  }
  const days = [...byDate.values()].sort((a, b) => a.date.localeCompare(b.date))
  const boundaries: VersionBoundary[] = []
  let prev: string | undefined
  for (const d of days) {
    if (d.modelName === undefined) continue
    if (prev !== undefined && d.modelName !== prev) boundaries.push({ date: d.date, label: d.modelName })
    prev = d.modelName
  }
  return {
    days,
    boundaries,
    hasBrain: days.some((d) => d.brain != null),
    modelIds: days.flatMap((d) => (d.modelId != null && d.model != null ? [d.modelId] : [])),
    brainIds: days.flatMap((d) => (d.brainId != null && d.brain != null ? [d.brainId] : [])),
  }
}

/** Runs of consecutive days that have a value; a missing day ends the run, so the line breaks there. */
export function segments(days: ChartDay[], key: 'model' | 'brain'): Array<Array<[number, number]>> {
  const out: Array<Array<[number, number]>> = []
  let cur: Array<[number, number]> = []
  days.forEach((d, i) => {
    const v = d[key]
    if (v == null) {
      if (cur.length) out.push(cur)
      cur = []
    } else cur.push([i, v])
  })
  if (cur.length) out.push(cur)
  return out
}

const shortDate = (iso: string) =>
  new Date(`${iso}T00:00:00`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })

/** The words shown for one day. */
export function readout(d: ChartDay, hasBrain: boolean): string {
  const m = d.model != null ? `model score ${d.model} out of 100` : 'no model score saved'
  const b = d.brain != null ? `Brain score ${d.brain} out of 100` : hasBrain ? 'no Brain score saved' : ''
  return `${shortDate(d.date)}: ${[m, b].filter(Boolean).join(', ')}. A ranking number, not a chance of profit.`
}

const W = 320
const H = 120
const PX = 14
const PT = 10
const PB = 8
const CAP = 'a ranking number, not a chance of profit'

export function ScoreChart({
  horizonLabel,
  scores,
  brain,
  brainShown,
}: {
  horizonLabel: string
  /** Model score rows, newest first (as the read sends them). */
  scores: IntelScore[]
  brain: IntelBrainAssessment[] | undefined
  /** False when this reader does not get the Brain series at all. */
  brainShown: boolean
}) {
  const data = buildChartData([...scores].reverse(), brainShown ? [...(brain ?? [])].reverse() : undefined)
  const [picked, setPicked] = useState<number | null>(null)
  const n = data.days.length
  if (n === 0 || (n < 2 && !data.hasBrain && data.days[0]?.model == null)) return null
  const x = (i: number) => (n === 1 ? W / 2 : PX + (i / (n - 1)) * (W - 2 * PX))
  const y = (v: number) => PT + (1 - v / 100) * (H - PT - PB)
  const sel = Math.min(picked ?? n - 1, n - 1)
  const colW = n === 1 ? W : (W - 2 * PX) / (n - 1)
  const line = (key: 'model' | 'brain') =>
    segments(data.days, key).map((seg, k) =>
      seg.length === 1 ? (
        <circle key={`${key}${k}`} cx={x(seg[0]![0])} cy={y(seg[0]![1])} r={3} className={`sc-dot sc-${key}`} />
      ) : (
        <polyline
          key={`${key}${k}`}
          points={seg.map(([i, v]) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(' ')}
          className={`sc-line sc-${key}`}
        />
      ),
    )
  const ids = (label: string, list: number[]) =>
    list.length ? `${label} ${list.length > 4 ? `#${list[0]} to #${list[list.length - 1]}` : list.map((i) => `#${i}`).join(', ')}` : ''
  return (
    <div className="sc-wrap" data-testid={`score-chart-${horizonLabel}`}>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className="sc-svg"
        role="img"
        aria-label={`${horizonLabel} score by day, out of 100`}
      >
        {[0, 50, 100].map((g) => (
          <g key={g}>
            <line x1={PX} x2={W - PX} y1={y(g)} y2={y(g)} className="sc-grid" />
            <text x={2} y={y(g) + 3} className="sc-axis">
              {g}
            </text>
          </g>
        ))}
        {data.boundaries.map((b) => {
          const i = data.days.findIndex((d) => d.date === b.date)
          return (
            <g key={b.date} data-testid="score-version-boundary">
              <line x1={x(i)} x2={x(i)} y1={PT} y2={H - PB} className="sc-boundary" />
              <text x={x(i) > W / 2 ? x(i) - 3 : x(i) + 3} y={PT + 6} textAnchor={x(i) > W / 2 ? 'end' : 'start'} className="sc-axis">
                new model
              </text>
            </g>
          )
        })}
        {line('model')}
        {line('brain')}
        {data.days[sel] && (
          <line x1={x(sel)} x2={x(sel)} y1={PT} y2={H - PB} className="sc-pick" />
        )}
        {data.days.map((d, i) => (
          <rect
            key={d.date}
            x={x(i) - colW / 2}
            y={0}
            width={Math.max(colW, 6)}
            height={H}
            fill="transparent"
            tabIndex={0}
            aria-label={readout(d, data.hasBrain)}
            data-testid="score-day"
            onClick={() => setPicked(i)}
            onMouseEnter={() => setPicked(i)}
            onFocus={() => setPicked(i)}
          />
        ))}
      </svg>
      <p className="sc-readout" data-testid="score-readout" aria-live="polite">
        {data.days[sel] ? readout(data.days[sel]!, data.hasBrain) : ''}
      </p>
      <ul className="sc-legend" data-testid="score-legend">
        <li>
          <span className="sc-key sc-model" aria-hidden="true" /> Model score{' '}
          <span className="tm-dim">{ids('records', data.modelIds)}</span>
        </li>
        {data.hasBrain && (
          <li>
            <span className="sc-key sc-brain" aria-hidden="true" /> Brain score{' '}
            <span className="tm-dim">{ids('records', data.brainIds)}</span>
          </li>
        )}
      </ul>
      {brainShown && !data.hasBrain && (
        <p className="tm-dim sc-note" data-testid="score-no-brain">
          Brain score not recorded for these days.
        </p>
      )}
      <p className="tm-dim sc-note">
        Scores run 0 to 100: {CAP}. A gap means no score was saved that day.
        {data.boundaries.length > 0 && ` Dashed line: a different model starts (${data.boundaries.map((b) => `${shortDate(b.date)} ${b.label}`).join(', ')}).`}
      </p>
    </div>
  )
}
