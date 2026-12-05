// #688 Owner only: "Reports & charges" for the Groww Tracker. What you made on the shares you actually sold in Groww
// (by sale date, IST), the charges (always an estimate), and which sales are matched to an idea from the app.
// Closed until opened (one read then). Read-only: nothing here places or changes an order.

import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'

import { api } from '../api/client'
import { researchLabel } from './growwResearch'
import type { GrowwReportTrade, ReportLink, TrackerTotals } from '../api/types'
import { fmtBoughtOn, fmtPrice, signClass } from './trackerRules'

export const GROWW_REPORT_KEY = ['growwReport']

type Period = '7d' | '30d' | 'quarter' | 'custom'
const PERIODS: { id: Period; label: string }[] = [
  { id: '7d', label: '7 days' },
  { id: '30d', label: '30 days' },
  { id: 'quarter', label: 'This quarter' },
  { id: 'custom', label: 'Pick dates' },
]
const LINKS: { id: 'all' | ReportLink; label: string; hint: string }[] = [
  { id: 'all', label: 'All', hint: 'Every sale' },
  { id: 'linked', label: 'Linked', hint: 'Matched to an idea the app showed. Research experiments are marked.' },
  { id: 'unlinked', label: 'Unlinked', hint: 'Your own pick, not from the app' },
  { id: 'unresolved', label: 'Unresolved', hint: 'The app cannot tell yet' },
]
const CHARGE_LABEL: Record<string, string> = {
  brokerage: 'Brokerage',
  stt: 'Securities transaction tax',
  exchange: 'Exchange charge',
  sebi: 'SEBI fee',
  stamp: 'Stamp duty',
  dp: 'Demat (DP) charge',
  gst: 'GST',
}

const rs = (x: number | null | undefined) =>
  x == null ? '—' : `${x < 0 ? '−' : ''}₹${Math.abs(x).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`

export function TradeRow({ t }: { t: GrowwReportTrade }) {
  const pending = t.status === 'pending'
  return (
    <tr data-testid={`report-${t.key}`} data-status={t.status} data-link={t.link_state}>
      <th scope="row">
        <div className="gt-sym">{t.symbol}</div>
        <div className="gt-sub">{t.source === 'recorded_by_hand' ? 'Recorded by you' : 'From Groww trades'}</div>
        {researchLabel(t) && <div className="gt-sub">{researchLabel(t)}</div>}
      </th>
      <td>{fmtBoughtOn(t.sold_on)}</td>
      <td className="num">{t.quantity.toLocaleString('en-IN')}</td>
      <td className="num">{fmtPrice(t.sell_price)}</td>
      {pending ? (
        <td colSpan={3}>
          <span className="gt-badge gt-badge-warn">Pending</span> <span className="gt-sub">{t.pending_reason}</span>
        </td>
      ) : (
        <>
          <td className={`num ${signClass(t.gross)}`}>{rs(t.gross)}</td>
          <td className="num">
            {rs(t.charges?.total)}
            {t.charges && !t.charges.complete && <div className="gt-sub">incomplete</div>}
          </td>
          <td className={`num ${signClass(t.net)}`}>{rs(t.net)}</td>
        </>
      )}
      <td>
        <details>
          <summary>Fills and charges</summary>
          <ul className="gt-rep-fills gt-sub">
            {t.fills.map((f, i) => (
              <li key={i}>
                {f.kind === 'sell' ? 'Sold' : 'Bought'} {f.qty.toLocaleString('en-IN')} at {fmtPrice(f.price)} on{' '}
                {fmtBoughtOn(f.date)}
                {f.trade_id ? ` (trade ${f.trade_id})` : ''}
              </li>
            ))}
            {t.slices.map((s, i) => (
              <li key={`s${i}`}>
                {s.qty.toLocaleString('en-IN')} shares cost {fmtPrice(s.cost)} each (
                {s.method === 'fifo' ? 'matched to a stored buy, oldest first' : 'Groww’s average buy price'}):{' '}
                {rs(s.gross)}
              </li>
            ))}
            {t.charges &&
              Object.keys(CHARGE_LABEL).map((k) => (
                <li key={k}>
                  {CHARGE_LABEL[k]}: {rs((t.charges as unknown as Record<string, number>)[k])}
                </li>
              ))}
            {t.charges?.note && <li>{t.charges.note}</li>}
          </ul>
        </details>
      </td>
    </tr>
  )
}

/** `startOpen`: the Reports & charges tab shows it open; elsewhere it stays closed until asked. */
export function GrowwReportsPanel({ totals, startOpen = false }: { totals?: TrackerTotals | null; startOpen?: boolean }) {
  const [open, setOpen] = useState(startOpen)
  const [period, setPeriod] = useState<Period>('30d')
  const [link, setLink] = useState<'all' | ReportLink>('all')
  const [start, setStart] = useState('')
  const [end, setEnd] = useState('')
  const customReady = period !== 'custom' || (!!start && !!end && start <= end)
  const q = useQuery({
    queryKey: [...GROWW_REPORT_KEY, period, link, period === 'custom' ? start : '', period === 'custom' ? end : ''],
    queryFn: () => api.growwReport({ period, start, end, link }),
    enabled: open && customReady,
    retry: false,
  })
  const d = q.data
  const s = d?.summary
  return (
    <section className="gt-rep" aria-label="Reports and charges" data-testid="groww-report">
      {!startOpen && (
        <button type="button" className="gt-ghost" aria-expanded={open} onClick={() => setOpen(!open)} data-testid="report-toggle">
          {open ? 'Hide Reports & charges' : 'Reports & charges'}
        </button>
      )}
      {open && (
        <div className="gt-rep-body">
          <div className="gt-rep-bar" role="group" aria-label="Period">
            {PERIODS.map((p) => (
              <button key={p.id} type="button" className="gt-chip" aria-pressed={period === p.id} onClick={() => setPeriod(p.id)}>
                {p.label}
              </button>
            ))}
            {period === 'custom' && (
              <>
                <label className="tmn-small">
                  From <input type="date" value={start} onChange={(e) => setStart(e.target.value)} data-testid="report-start" />
                </label>
                <label className="tmn-small">
                  To <input type="date" value={end} onChange={(e) => setEnd(e.target.value)} data-testid="report-end" />
                </label>
              </>
            )}
          </div>
          {!customReady && <p className="tm-dim tmn-small">Pick a start date and an end date (start first).</p>}
          {customReady && q.isPending && <p className="tm-dim tmn-small">Working out your results…</p>}
          {q.isError && <p className="tm-neg tmn-small" role="alert">Could not load the report. Try again in a moment.</p>}
          {d && s && (
            <>
              <p className="tm-dim tmn-small" data-testid="report-basis">
                {fmtBoughtOn(d.period.start)} to {fmtBoughtOn(d.period.end)}. Closed sales are placed by the day you sold
                (India time). Open profit is as of the latest close
                {totals?.price_date ? ` (${fmtBoughtOn(totals.price_date)})` : ''}.
              </p>
              <p className={`tmn-small ${d.coverage.state === 'full' ? 'tm-dim' : 'gt-rep-note'}`} data-testid="report-coverage" data-state={d.coverage.state}>
                {d.coverage.state === 'empty' ? <b>Nothing to report yet. </b> : d.coverage.state === 'partial' ? <b>Partly covered. </b> : null}
                {d.coverage.note}
                {d.coverage.manual_sales_included ? ' Sales you recorded by hand are included at your average buy price.' : ''}
              </p>
              <div className="gt-rep-bar" role="group" aria-label="Which sales">
                {LINKS.map((l) => (
                  <button key={l.id} type="button" className="gt-chip" title={l.hint} aria-pressed={link === l.id} onClick={() => setLink(l.id)}>
                    {l.label}
                    {l.id !== 'all' ? ` (${d.counts[l.id]})` : ''}
                  </button>
                ))}
              </div>
              <div className="gt-rep-cards" data-testid="report-cards">
                <div className="gt-rep-card" data-testid="report-open">
                  <div className="gt-sum-l">Open profit (not sold yet)</div>
                  <div className={`gt-sum-v num ${signClass(totals?.pnl)}`}>{rs(totals?.pnl)}</div>
                  <div className="tm-dim tmn-small">
                    {totals?.pnl == null ? 'No priced holdings yet.' : `At the close of ${fmtBoughtOn(totals.price_date)}.`}
                  </div>
                </div>
                <div className="gt-rep-card" data-testid="report-gross">
                  <div className="gt-sum-l">Profit before charges</div>
                  <div className={`gt-sum-v num ${signClass(s.gross)}`}>{rs(s.gross)}</div>
                  <div className="tm-dim tmn-small">{s.trades} sales</div>
                </div>
                <div className="gt-rep-card" data-testid="report-charges">
                  <div className="gt-sum-l">Charges (estimated)</div>
                  <div className="gt-sum-v num">{rs(s.charges)}</div>
                  <div className="tm-dim tmn-small">
                    {s.charges_complete ? 'Estimated from Groww’s price list.' : 'Incomplete: some buying charges are unknown.'}
                  </div>
                </div>
                <div className="gt-rep-card" data-testid="report-net">
                  <div className="gt-sum-l">Profit after charges</div>
                  <div className={`gt-sum-v num ${signClass(s.net)}`}>{rs(s.net)}</div>
                  <div className="tm-dim tmn-small">Estimated</div>
                </div>
              </div>
              {s.pending > 0 && (
                <p className="gt-rep-note tmn-small" data-testid="report-pending">
                  {s.pending} sale{s.pending === 1 ? '' : 's'} pending: a buy price or sell price is missing. They are
                  listed below but not added into the totals.
                </p>
              )}
              {d.trades.length > 0 ? (
                <table className="gt-rct" data-testid="report-table">
                  <thead>
                    <tr>
                      <th>Stock</th>
                      <th>Sold on</th>
                      <th>Shares</th>
                      <th>Sold at</th>
                      <th>Before charges</th>
                      <th>Charges</th>
                      <th>After charges</th>
                      <th>Details</th>
                    </tr>
                  </thead>
                  <tbody>
                    {d.trades.map((t) => (
                      <TradeRow key={t.key} t={t} />
                    ))}
                  </tbody>
                </table>
              ) : (
                d.coverage.state !== 'empty' && <p className="tm-dim tmn-small">No sales in this period{link !== 'all' ? ' for this filter' : ''}.</p>
              )}
              <p className="tm-dim tmn-small" data-testid="report-schedule">
                Charges are <b>estimates</b> from{' '}
                <a href={d.schedule.source_url} target="_blank" rel="noreferrer">Groww’s price list</a> read on{' '}
                {fmtBoughtOn(d.schedule.checked_on)}. None are confirmed by Groww. {d.schedule.unverified.join(' ')}
              </p>
              <p className="tm-dim tmn-small">
                Ideas you skipped: see the <Link to="/trademind/testing">idea reports</Link>.
              </p>
            </>
          )}
        </div>
      )}
    </section>
  )
}
