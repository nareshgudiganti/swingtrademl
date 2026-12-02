import { useCallback, useEffect, useState } from 'react'

import { ErrorBox, Loading } from '../components/Loading'
import type { BarFreshness } from '../api/types'
import type { AdminCall } from './AdminModules'

// Admin only, read only (#565): daily price bars that reached us late, or were changed after we stored them. The
// ingestion writer already records both; this screen only shows them. Nothing here changes a price or a decision.

export type LateRow = { symbol: string; day: string; due_by: string; received_at: string; late_by_hours: number }
export type HistoryRow = { symbol: string; bars: number; first_day: string; last_day: string; received_at: string }
export type CorrectionRow = {
  id: number
  symbol: string
  day: string
  corrected_at: string
  old_close: number
  new_close: number
  close_change_pct: number | null
  old_volume: number
  new_volume: number
}
export type ArrivalBucket = 'same_day' | 'before_next_open' | 'after_next_open'
export type ArrivalSession = {
  day: string
  first_received: string
  first_bucket: ArrivalBucket
} & Record<ArrivalBucket, number>
export type ArrivalTiming = {
  note: string
  first_bucket_counts: Record<ArrivalBucket, number>
  sessions: ArrivalSession[]
}
export type CandleLog = {
  window_days: number
  late_rule: string
  history_rule: string
  unknown_note: string
  late_total: number
  late: LateRow[]
  history_loaded_later: HistoryRow[]
  corrections_total: number
  corrections: CorrectionRow[]
  /** Optional: an older server does not send it. */
  arrival_timing?: ArrivalTiming
  /** Optional: an older server does not send it. */
  coverage?: Coverage
}
export type Coverage = {
  expected_session: string
  due_session: string
  counts: Record<BarFreshness['status'], number>
  market_wide_gap: string | null
  note: string | null
  stocks: (BarFreshness & { symbol: string })[]
}

const STATUS_WORDS: [BarFreshness['status'], string][] = [
  ['current', 'Up to date'],
  ['awaiting', 'Waiting for the day’s prices'],
  ['stale', 'Out of date'],
  ['incomplete', 'Incomplete'],
  ['missing', 'No prices at all'],
]

// #353: every watchlist stock judged by the one freshness contract (core/bar_freshness.py). A day's prices are
// "waiting" after the close and only "out of date" from the next market open.
function CoverageView({ cov }: { cov: Coverage }) {
  const behind = cov.stocks.filter((r) => r.status !== 'current')
  return (
    <>
      <h3>Are the watchlist prices in?</h3>
      <p>
        Newest finished market day: {day(cov.expected_session)}. A day’s prices count as out of date from the next
        market open.
      </p>
      <ul>
        {STATUS_WORDS.map(([k, words]) => (
          <li key={k}>
            {words}: {cov.counts[k]}
          </li>
        ))}
      </ul>
      {cov.note && <p role="alert">{cov.note}</p>}
      {behind.length > 0 && (
        <table className="table">
          <thead>
            <tr>
              <th>Stock</th>
              <th>Newest prices</th>
              <th>Why</th>
            </tr>
          </thead>
          <tbody>
            {behind.map((r) => (
              <tr key={r.symbol}>
                <td>{r.symbol}</td>
                <td>{r.latest_available ? day(r.latest_available) : 'none'}</td>
                <td>{r.reason}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  )
}

const BUCKET_WORDS: Record<ArrivalBucket, string> = {
  same_day: 'Same day',
  before_next_open: 'Next day, before the open',
  after_next_open: 'After the next open',
}
const sessions = (n: number) => `${n} session${n === 1 ? '' : 's'}`

// #316: when each day's prices first reached us, measured from the stored arrival times, so the "which bar should
// exist at 4 pm" question is answered from evidence. It is our download time, not the provider's publication time.
function ArrivalTimingView({ timing }: { timing: ArrivalTiming }) {
  const buckets = Object.keys(BUCKET_WORDS) as ArrivalBucket[]
  return (
    <>
      <h3>When prices first reached us</h3>
      <p>{timing.note}</p>
      <ul>
        {buckets.map((b) => (
          <li key={b}>
            {BUCKET_WORDS[b]}: {sessions(timing.first_bucket_counts[b])}
          </li>
        ))}
      </ul>
      {timing.sessions.length > 0 && (
        <table className="table">
          <thead>
            <tr>
              <th>Day of the price</th>
              <th>First arrived</th>
              <th>Stocks same day</th>
              <th>Next day, before the open</th>
              <th>After the next open</th>
            </tr>
          </thead>
          <tbody>
            {timing.sessions.map((r) => (
              <tr key={r.day}>
                <td>{day(r.day)}</td>
                <td>{when(r.first_received)}</td>
                <td>{r.same_day}</td>
                <td>{r.before_next_open}</td>
                <td>{r.after_next_open}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  )
}

const when = (iso: string) => new Date(iso).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata' }) + ' IST'
// `day` is already the India date (YYYY-MM-DD); read it as a plain date so no time zone can shift it.
const day = (iso: string) =>
  new Date(`${iso}T00:00:00Z`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' })
const num = (x: number) => x.toLocaleString('en-IN', { maximumFractionDigits: 2 })
const pct = (x: number | null) => (x == null ? 'unknown' : `${x > 0 ? '+' : ''}${(x * 100).toFixed(2)}%`)

export function CandleLogView({ data }: { data: CandleLog }) {
  return (
    <div>
      <h2 style={{ marginTop: 0 }}>Late and corrected prices</h2>
      <p>
        Last {data.window_days} days. This page only shows information. Nothing here changes a price, a score or a
        decision.
      </p>
      {data.coverage && <CoverageView cov={data.coverage} />}
      {data.arrival_timing && <ArrivalTimingView timing={data.arrival_timing} />}
      <h3>Prices that arrived late</h3>
      <p>
        {data.late_rule} {data.unknown_note}
      </p>
      {data.late.length === 0 ? (
        <p>No late prices in this period.</p>
      ) : (
        <>
          {data.late_total > data.late.length && (
            <p>
              Showing the newest {data.late.length} of {data.late_total}.
            </p>
          )}
          <table className="table">
            <thead>
              <tr>
                <th>Stock</th>
                <th>Day of the price</th>
                <th>Needed by</th>
                <th>Arrived</th>
                <th>Late by</th>
              </tr>
            </thead>
            <tbody>
              {data.late.map((r) => (
                <tr key={`${r.symbol}-${r.day}`}>
                  <td>{r.symbol}</td>
                  <td>{day(r.day)}</td>
                  <td>{when(r.due_by)}</td>
                  <td>{when(r.received_at)}</td>
                  <td>{r.late_by_hours} hours</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
      <h3>History loaded later</h3>
      <p>{data.history_rule}</p>
      {data.history_loaded_later.length === 0 ? (
        <p>No history loaded later in this period.</p>
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th>Stock</th>
              <th>Days of prices</th>
              <th>From</th>
              <th>To</th>
              <th>Arrived</th>
            </tr>
          </thead>
          <tbody>
            {data.history_loaded_later.map((h) => (
              <tr key={h.symbol}>
                <td>{h.symbol}</td>
                <td>{h.bars}</td>
                <td>{day(h.first_day)}</td>
                <td>{day(h.last_day)}</td>
                <td>{when(h.received_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <h3>Prices changed after we stored them</h3>
      {data.corrections_total > data.corrections.length && (
        <p>
          Showing the newest {data.corrections.length} of {data.corrections_total}.
        </p>
      )}
      {data.corrections.length === 0 ? (
        <p>No corrected prices in this period.</p>
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th>Stock</th>
              <th>Day of the price</th>
              <th>Changed</th>
              <th>Close before → after</th>
              <th>Change</th>
              <th>Volume before → after</th>
            </tr>
          </thead>
          <tbody>
            {data.corrections.map((r) => (
              <tr key={r.id}>
                <td>{r.symbol}</td>
                <td>{day(r.day)}</td>
                <td>{when(r.corrected_at)}</td>
                <td>
                  ₹{num(r.old_close)} → ₹{num(r.new_close)}
                </td>
                <td>{pct(r.close_change_pct)}</td>
                <td>
                  {num(r.old_volume)} → {num(r.new_volume)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  )
}

export default function AdminCandles({ call, onExpired }: { call: AdminCall; onExpired: () => void }) {
  const [data, setData] = useState<CandleLog | null>(null)
  const [error, setError] = useState<unknown>(null)
  const load = useCallback(() => {
    call<CandleLog>('/admin/console/candle-log')
      .then(setData)
      .catch((e: { code?: string | null }) => (e.code === 'mfa_required' ? onExpired() : setError(e)))
  }, [call, onExpired])
  useEffect(load, [load])
  if (error != null) return <ErrorBox error={error} />
  if (data === null) return <Loading label="Loading late and corrected prices…" />
  return <CandleLogView data={data} />
}
