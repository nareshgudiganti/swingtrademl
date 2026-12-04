// #685 Owner only: each Groww holding next to what the tracker shows, and why they differ. Closed until the owner
// opens it (one read then). Read-only: nothing here changes a row or places an order; the owner acts in Groww.

import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'

import { api } from '../api/client'
import type { GrowwReconcileRow, ReconcileStatus } from '../api/types'
import { RECONCILE_LABEL, fmtIstStamp, fmtPrice } from './trackerRules'

export const GROWW_RECONCILE_KEY = ['growwReconcile']

const ORDER: ReconcileStatus[] = ['check', 'unmatched', 'fills', 'match']

const qty = (n: number | null) => (n == null ? '—' : n.toLocaleString('en-IN'))

function Row({ r }: { r: GrowwReconcileRow }) {
  return (
    <tr data-testid={`reconcile-${r.symbol ?? r.groww_symbol ?? r.isin}`} data-status={r.status}>
      <th scope="row">
        <div className="gt-sym">{r.symbol ?? r.groww_symbol ?? r.isin}</div>
        {r.groww_symbol && r.groww_symbol !== r.symbol && <div className="gt-sub">Groww: {r.groww_symbol}</div>}
      </th>
      <td className="num">{qty(r.groww_qty)}</td>
      <td className="num">{fmtPrice(r.groww_avg)}</td>
      <td className="num">{qty(r.app_qty)}</td>
      <td className="num">{fmtPrice(r.app_avg)}</td>
      <td>
        <span className={`gt-rc gt-rc-${r.status}`}>{RECONCILE_LABEL[r.status]}</span>
        <div className="gt-sub">{r.note}</div>
        {r.pending_sale_qty != null && (
          <div className="gt-sub">{qty(r.pending_sale_qty)} sold shares have no price yet</div>
        )}
      </td>
    </tr>
  )
}

export function GrowwReconcilePanel() {
  const [open, setOpen] = useState(false)
  const q = useQuery({ queryKey: GROWW_RECONCILE_KEY, queryFn: api.growwReconcile, enabled: open })
  const rows = [...(q.data?.rows ?? [])].sort((a, b) => ORDER.indexOf(a.status) - ORDER.indexOf(b.status))
  const counts = q.data?.counts ?? {}
  const issues = (counts.check ?? 0) + (counts.unmatched ?? 0)
  return (
    <section className="gt-rcp" aria-label="Check against Groww" data-testid="groww-reconcile">
      <button type="button" className="gt-ghost" aria-expanded={open} onClick={() => setOpen(!open)} data-testid="reconcile-toggle">
        {open ? 'Hide the check against Groww' : 'Check against Groww'}
      </button>
      {open && q.isPending && <p className="tm-dim tmn-small">Comparing with Groww…</p>}
      {open && q.isError && <p className="tm-neg tmn-small" role="alert">Could not load the check. Try again in a moment.</p>}
      {open && q.data && (
        <>
          <p className="tmn-small" data-testid="reconcile-summary">
            {rows.length === 0
              ? 'Nothing to compare yet. Press Refresh first.'
              : issues === 0
                ? `All ${rows.length} match Groww${counts.fills ? ` (${counts.fills} explained by today's trades)` : ''}.`
                : `${issues} of ${rows.length} need a look.`}{' '}
            <span className="tm-dim">Groww's list from {fmtIstStamp(q.data.synced_at) ?? '—'}.</span>
          </p>
          {rows.length > 0 && (
            <div className="gt-tbl" role="region" aria-label="Groww check, scroll sideways to see more" tabIndex={0}>
              <table className="gt-rct">
                <thead>
                  <tr>
                    <th scope="col">Stock</th>
                    <th scope="col">Groww shares</th>
                    <th scope="col">Groww avg buy</th>
                    <th scope="col">Tracker shares</th>
                    <th scope="col">Tracker avg buy</th>
                    <th scope="col">Result</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <Row key={r.isin} r={r} />
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <p className="tm-dim tmn-small">
            Groww lists a stock bought or sold today only after settlement (next working day), so today's trades can
            explain a difference. Prices are not compared here: Groww's own value uses its live price.
          </p>
        </>
      )}
    </section>
  )
}
