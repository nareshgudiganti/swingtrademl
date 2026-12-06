import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'

import { api } from '../api/client'
import { Empty, ErrorBox, Loading } from '../components/Loading'
import Modal from '../components/Modal'
import type { TrackRecordSignal } from '../api/types'
import { formatCurrency, formatDate } from '../lib/format'
import { EXPERIMENT_LABEL, isResearchSignal } from '../trademind/recommendation'
import { StockIntelCollectionPanel } from '../trademind/StockIntelPanel'
import { SCORE_NOTE, scorePoints, signalScore } from '../trademind/scoreText'

const OUTCOME_LABEL: Record<string, { label: string; icon: string }> = {
  TARGET_HIT: { label: 'Hit Target', icon: '🟢' },
  STOP_LOSS_HIT: { label: 'Hit Stop', icon: '🔴' },
  EXPIRED_NO_HIT: { label: 'Expired, no hit', icon: '⚫' },
}

function statusFor(row: TrackRecordSignal): { label: string; icon: string } {
  // A brain idea from the blind trial: its result is sealed until the trial's evaluation.
  if (row.sealed) return { label: 'Sealed (blind trial)', icon: '•' }
  if (row.outcome) return OUTCOME_LABEL[row.outcome] ?? { label: row.outcome, icon: '•' }
  return { label: 'Open', icon: '⚪' }
}

/** "30 (a ranking number, not a chance of profit)", or a dash when there is none. */
function scoreText(score: number | null): string {
  const p = scorePoints(score)
  return p == null ? '—' : `${p} (${SCORE_NOTE})`
}

function resultPctFor(row: TrackRecordSignal): number | null {
  return row.was_executed && row.trade_return_pct != null ? row.trade_return_pct : row.outcome_pct
}

/** "Long-term" vs "Swing" is derived client-side from the strategy name
 * rather than a new backend field — see
 * docs/superpowers/plans/2026-09-12-long-term-stock-picks.md Task 5. */
function horizonTagFor(row: TrackRecordSignal): 'Swing' | 'Long-term' {
  return row.strategy_name.toLowerCase().includes('long_term') ? 'Long-term' : 'Swing'
}

export function SignalDetail({ row }: { row: TrackRecordSignal }) {
  return (
    <>
      <h2>{row.symbol} — signal detail</h2>
      {isResearchSignal(row) && (
        <p>
          <strong>{EXPERIMENT_LABEL}.</strong>
        </p>
      )}
      <p>
        <strong>Strategy:</strong> {row.strategy_name} ({row.mode})
      </p>
      <p>
        <strong>Model score:</strong> {scoreText(signalScore(row))}
      </p>
      <p>
        <strong>Reason:</strong> {row.reason ?? '—'}
      </p>
      {row.was_executed && (
        <p>
          <strong>Actual trade result:</strong>{' '}
          {row.trade_net_pnl != null ? formatCurrency(row.trade_net_pnl) : 'pending'}
          {row.trade_return_pct != null ? ` (${(row.trade_return_pct * 100).toFixed(1)}%)` : ''}
        </p>
      )}
    </>
  )
}

export default function ScanResults() {
  const [selected, setSelected] = useState<TrackRecordSignal | null>(null)
  const scanResults = useQuery({ queryKey: ['scanResults'], queryFn: api.scanResults })

  const rows = useMemo(() => scanResults.data ?? [], [scanResults.data])

  return (
    <>
      <div className="page-head">
        <h1>Scan Results</h1>
      </div>

      {scanResults.isLoading && <Loading />}
      {scanResults.isError && <ErrorBox error={scanResults.error as Error} />}
      {!scanResults.isLoading && rows.length === 0 && (
        <Empty label="No signals with a stop and target have been generated yet." />
      )}

      {rows.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Stock</th>
                <th>Cap tier</th>
                <th>Horizon</th>
                <th>Called on</th>
                <th>Entry</th>
                <th>Stop</th>
                <th>Target</th>
                <th>Current</th>
                <th>Status</th>
                <th>Result</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => {
                const status = statusFor(row)
                const resultPct = resultPctFor(row)
                const horizonTag = horizonTagFor(row)
                return (
                  <tr key={row.signal_id} onClick={() => setSelected(row)} style={{ cursor: 'pointer' }}>
                    <td>
                      {row.symbol}
                      {isResearchSignal(row) && <div className="muted">{EXPERIMENT_LABEL}</div>}
                    </td>
                    <td>{row.cap_tier}</td>
                    <td>
                      <span className={`badge ${horizonTag === 'Long-term' ? 'badge-paper' : 'badge-hold'}`}>
                        {horizonTag}
                      </span>
                    </td>
                    <td>
                      {formatDate(row.generated_at)} <span className="muted">({row.age_days}d ago)</span>
                    </td>
                    <td>{formatCurrency(row.price)}</td>
                    <td>{formatCurrency(row.stop_loss)}</td>
                    <td>{formatCurrency(row.take_profit)}</td>
                    <td>{row.current_price != null ? formatCurrency(row.current_price) : '—'}</td>
                    <td>
                      {status.icon} {status.label}
                    </td>
                    <td className={resultPct != null ? (resultPct >= 0 ? 'pos' : 'neg') : undefined}>
                      {resultPct != null ? `${(resultPct * 100).toFixed(1)}%` : '—'}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      <StockIntelCollectionPanel title="Latest model readings by horizon" onlySymbols={rows.map((r) => r.symbol)} />

      {selected && (
        <Modal onClose={() => setSelected(null)}>
          <SignalDetail row={selected} />
        </Modal>
      )}
    </>
  )
}
