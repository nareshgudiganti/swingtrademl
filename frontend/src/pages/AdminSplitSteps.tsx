import { useCallback, useEffect, useState } from 'react'

import { ErrorBox, Loading } from '../components/Loading'
import type { AdminCall } from './AdminModules'

// Admin only, read only (#464): stocks whose stored prices still hold a split or bonus drop that was never adjusted.
// Until the drop leaves the 252-session window, the long model inputs read it as a crash. Nothing here changes a price,
// a score or a decision; fixing it needs the owner's trial-change approval (docs/architecture/464-split-adjustment.md).

export type SplitStepRow = {
  symbol: string
  ex_date: string
  action: string
  source: string
  status: string
  prev_close: number | null
  ex_close: number | null
  sessions_since: number
  sessions_left: number
  message: string
}
export type SplitReport = {
  as_of: string
  lookback_sessions: number
  rule: string
  note: string
  checked: number
  adjusted: number
  unclear: number
  no_prices: number
  stocks: SplitStepRow[]
}

// Dates arrive as India dates (YYYY-MM-DD); read them as plain dates so no time zone can shift them.
const day = (iso: string) =>
  new Date(`${iso}T00:00:00Z`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' })
const price = (x: number | null) => (x == null ? 'unknown' : `₹${x}`)

export function SplitStepsView({ data }: { data: SplitReport }) {
  return (
    <div>
      <h2 style={{ marginTop: 0 }}>Split and bonus prices not adjusted</h2>
      <p>
        Checked on {day(data.as_of)}. This page only shows information. Nothing here changes a price, a score or a
        decision.
      </p>
      <p>{data.rule}</p>
      <p>
        {data.checked} recorded splits and bonuses checked: {data.stocks.length} not adjusted and still inside the last{' '}
        {data.lookback_sessions} sessions, {data.adjusted} already adjusted, {data.unclear} unclear, {data.no_prices}{' '}
        without prices to check.
      </p>
      {data.stocks.length === 0 ? (
        <p>No stock has an unadjusted split or bonus in its last {data.lookback_sessions} sessions.</p>
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th>Stock</th>
              <th>Action</th>
              <th>Ex-date</th>
              <th>Close before → on the day</th>
              <th>Sessions left</th>
              <th>What it means</th>
            </tr>
          </thead>
          <tbody>
            {data.stocks.map((r) => (
              <tr key={`${r.symbol}-${r.ex_date}`}>
                <td>{r.symbol}</td>
                <td>{r.action}</td>
                <td>{day(r.ex_date)}</td>
                <td>
                  {price(r.prev_close)} → {price(r.ex_close)}
                </td>
                <td>{r.sessions_left}</td>
                <td>{r.message}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <p>{data.note}</p>
    </div>
  )
}

export default function AdminSplitSteps({ call, onExpired }: { call: AdminCall; onExpired: () => void }) {
  const [data, setData] = useState<SplitReport | null>(null)
  const [error, setError] = useState<unknown>(null)
  const load = useCallback(() => {
    call<SplitReport>('/admin/console/split-steps')
      .then(setData)
      .catch((e: { code?: string | null }) => (e.code === 'mfa_required' ? onExpired() : setError(e)))
  }, [call, onExpired])
  useEffect(load, [load])
  if (error != null) return <ErrorBox error={error} />
  if (data === null) return <Loading label="Loading split and bonus checks…" />
  return <SplitStepsView data={data} />
}
