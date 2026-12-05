// #687 "Trade Activity" tab of the Groww Tracker: every Groww trade the app knows (live capture and backfilled from
// a downloaded report), and the report import. The import is two steps: Preview (writes nothing) then Add. Display
// and bookkeeping only: nothing here places an order.

import { useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api } from '../api/client'
import { QueryNotice } from './PageState'
import { ROW_STATE_LABEL, SOURCE_LABEL, buyDateText, importSummary, linkText, tradeWhen } from './growwTradeRules'
import type { ImportResult } from './growwTradeTypes'
import { fmtPrice } from './trackerRules'

export const GROWW_TRADES_KEY = ['growwTrades']

function errorText(e: unknown): string {
  return e instanceof Error && e.message ? e.message : 'Something went wrong. Try again.'
}

function ImportPanel() {
  const client = useQueryClient()
  const input = useRef<HTMLInputElement>(null)
  const [file, setFile] = useState<File | null>(null)
  const [preview, setPreview] = useState<ImportResult | null>(null)
  const [done, setDone] = useState<ImportResult | null>(null)

  const previewM = useMutation({
    mutationFn: (f: File) => api.growwImportPreview(f),
    onSuccess: (r) => {
      setPreview(r)
      setDone(null)
    },
  })
  const applyM = useMutation({
    mutationFn: ({ f, token }: { f: File; token: string }) => api.growwImportApply(f, token),
    onSuccess: (r) => {
      setDone(r)
      setPreview(null)
      void client.invalidateQueries({ queryKey: GROWW_TRADES_KEY })
      void client.invalidateQueries({ queryKey: ['myWatchlistTracker'] })
    },
  })
  const shown = done ?? preview
  const error = previewM.error ?? applyM.error

  return (
    <section className="gt-imp tmn-card" aria-label="Add trades from a Groww report" data-testid="groww-import">
      <h3 className="gt-h3">Add older trades from a Groww report</h3>
      <p className="tm-dim tmn-small">
        Download your trade history from Groww as a CSV file and choose it here. You see what would change first;
        nothing is saved until you press Add. Trades already here are never added twice.
      </p>
      <div className="gt-imp-row">
        <input
          ref={input}
          type="file"
          accept=".csv,text/csv"
          aria-label="Groww trade report (CSV)"
          data-testid="import-file"
          onChange={(e) => {
            setFile(e.target.files?.[0] ?? null)
            setPreview(null)
            setDone(null)
            previewM.reset()
            applyM.reset()
          }}
        />
        <button
          type="button"
          className="gt-ghost"
          disabled={!file || previewM.isPending}
          onClick={() => file && previewM.mutate(file)}
          data-testid="import-preview"
        >
          {previewM.isPending ? 'Reading…' : 'Preview'}
        </button>
        {preview && file && preview.counts.new > 0 && (
          <button
            type="button"
            className="gt-ghost"
            disabled={applyM.isPending}
            onClick={() => applyM.mutate({ f: file, token: preview.token })}
            data-testid="import-apply"
          >
            {applyM.isPending ? 'Adding…' : `Add ${preview.counts.new} trade${preview.counts.new === 1 ? '' : 's'}`}
          </button>
        )}
      </div>
      {error && (
        <p className="tm-neg tmn-small" role="alert" data-testid="import-error">
          {errorText(error)}
        </p>
      )}
      {shown && (
        <div data-testid="import-result">
          <p className="tmn-small" data-testid="import-summary">
            {done ? 'Done. ' : 'Preview. '}
            {importSummary(shown, done != null)}
          </p>
          {shown.buy_dates.length > 0 && (
            <ul className="tmn-small" data-testid="import-dates">
              {shown.buy_dates.map((b) => (
                <li key={b.symbol}>{buyDateText(b, done != null)}</li>
              ))}
            </ul>
          )}
          {shown.rows.some((r) => r.state !== 'already_present') && (
            <div className="gt-tbl" role="region" aria-label="Report rows, scroll sideways to see more" tabIndex={0}>
              <table className="gt-rct">
                <thead>
                  <tr>
                    <th scope="col">Row</th>
                    <th scope="col">Stock</th>
                    <th scope="col">Result</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.rows
                    .filter((r) => r.state !== 'already_present')
                    .map((r) => (
                      <tr key={r.row} data-state={r.state}>
                        <td className="num">{r.row}</td>
                        <td>{r.symbol ?? '—'}</td>
                        <td>
                          {ROW_STATE_LABEL[r.state]}
                          {r.reason_text && <div className="gt-sub">{r.reason_text}</div>}
                        </td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
          )}
          {shown.rows_truncated && <p className="tm-dim tmn-small">Only the first rows are listed here; all were checked.</p>}
        </div>
      )}
    </section>
  )
}

export default function GrowwTradeActivity() {
  const q = useQuery({ queryKey: GROWW_TRADES_KEY, queryFn: api.growwTrades, retry: false, staleTime: 30_000 })
  const items = q.data?.items ?? []
  return (
    <div className="gt-activity" data-testid="trade-activity">
      <ImportPanel />
      <QueryNotice q={q} what="your trade activity" />
      {q.data && items.length === 0 && (
        <p className="tm-dim tmn-small" data-testid="trade-activity-empty">
          No Groww trades yet. They appear here after a refresh, or when you add a Groww report above.
        </p>
      )}
      {items.length > 0 && (
        <div className="gt-tbl" role="region" aria-label="Trades, scroll sideways to see more" tabIndex={0}>
          <table className="gt-rct" data-testid="trade-activity-table">
            <thead>
              <tr>
                <th scope="col">Stock</th>
                <th scope="col">When (IST)</th>
                <th scope="col">Buy or sell</th>
                <th scope="col">Shares</th>
                <th scope="col">Price</th>
                <th scope="col">Source</th>
                <th scope="col">App idea</th>
              </tr>
            </thead>
            <tbody>
              {items.map((t, i) => {
                const link = linkText(t.link)
                return (
                  <tr key={`${t.stock}-${t.trade_date}-${i}`} data-side={t.side}>
                    <th scope="row">{t.stock}</th>
                    <td>{tradeWhen(t)}</td>
                    <td>{t.side === 'BUY' ? 'Buy' : 'Sell'}</td>
                    <td className="num">{t.quantity.toLocaleString('en-IN')}</td>
                    <td className="num">{fmtPrice(t.price)}</td>
                    <td>{SOURCE_LABEL[t.source]}</td>
                    <td data-link={t.link?.state ?? 'none'}>
                      {link.label}
                      {link.reason && <div className="gt-sub">{link.reason}</div>}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
