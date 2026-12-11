// Records: finished paper trades by period (day, month, quarter, calendar quarter, Indian financial year or your own dates), filtered by
// stock and horizon, with a file download that adds up to this table to the paisa (features 6 + 7). Display only:
// every figure comes from the server, which works in whole paise and writes the same totals into the file.

import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'

import { api } from '../api/client'
import { Card, Seg } from './ui'
import { QueryNotice } from './PageState'
import {
  NOT_RECORDED_NOTE, PERIOD_LABEL, calendarQuarterChoices, calendarQuarterLabel, customRangeProblem, fyChoices, fyLabel, reportParams,
  type PaperReport, type ReportPeriod, type ReportQuery, type ReportTotals,
} from './paperReport'

type Range = 'all' | 'fy' | 'cq' | 'custom'

export const rupees = (s: string) => {
  const neg = s.startsWith('-')
  const [whole, frac] = (neg ? s.slice(1) : s).split('.')
  const grouped = Number(whole).toLocaleString('en-IN')
  return `${neg ? '−' : ''}₹${grouped}.${frac ?? '00'}`
}

export function saveCsv(file: Blob | string, name = 'paper-trades.csv') {
  // A Blob from the server is saved as it came (byte-order mark included); only a plain string is wrapped.
  const blob = typeof file === 'string' ? new Blob([file], { type: 'text/csv;charset=utf-8' }) : file
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = name
  a.click()
  URL.revokeObjectURL(url)
}

export function PaperReportCard() {
  const [period, setPeriod] = useState<ReportPeriod>('month')
  const [range, setRange] = useState<Range>('all')
  const [fy, setFy] = useState(() => fyChoices(new Date())[0]!)
  const [cq, setCq] = useState(() => calendarQuarterChoices(new Date())[0]!)
  const [since, setSince] = useState('')
  const [until, setUntil] = useState('')
  const [horizon, setHorizon] = useState<number | undefined>(undefined)
  const [securityId, setSecurityId] = useState<number | undefined>(undefined)
  const [busy, setBusy] = useState(false)
  const [fileError, setFileError] = useState(false)

  const customProblem = range === 'custom' ? customRangeProblem(since, until) : null
  const base: ReportQuery = {
    period: range === 'custom' ? 'custom' : period,
    ...(range === 'fy' ? { fy } : {}),
    ...(range === 'cq' ? { calendarQuarter: cq } : {}),
    ...(range === 'custom' ? { since, until } : {}),
    ...(horizon !== undefined ? { horizon } : {}),
  }
  const withStock: ReportQuery = { ...base, ...(securityId !== undefined ? { securityId } : {}) }
  const enabled = customProblem === null
  const everyStock = useQuery({
    queryKey: ['paper-report', 'stocks', reportParams(base), base.period],
    queryFn: () => api.paperReport(base.period, { ...reportParams(base), row_limit: 2000 }),
    enabled,
  })
  const filtered = useQuery({
    queryKey: ['paper-report', reportParams(withStock), withStock.period],
    queryFn: () => api.paperReport(withStock.period, reportParams(withStock)),
    enabled: enabled && securityId !== undefined,
  })
  const q = securityId !== undefined ? filtered : everyStock
  const report: PaperReport | undefined = q.data
  const stocks = useMemo(() => {
    const m = new Map<number, string>()
    for (const r of everyStock.data?.rows ?? []) if (r.security_id !== null) m.set(r.security_id, r.symbol)
    return [...m.entries()].sort((a, b) => a[1].localeCompare(b[1]))
  }, [everyStock.data])

  async function download() {
    setBusy(true)
    setFileError(false)
    try {
      saveCsv(await api.paperReportCsv(reportParams(withStock)))
    } catch {
      setFileError(true)
    } finally {
      setBusy(false)
    }
  }

  const head = ['Period', 'Trades', 'Made money', 'Lost money', 'Before costs', 'Costs', 'After costs']
  const line = (label: string, t: ReportTotals, bold = false) => (
    <tr key={label}>
      <td>{bold ? <strong>{label}</strong> : label}</td>
      <td className="tm-right">{t.trades}</td>
      <td className="tm-right">{t.wins}</td>
      <td className="tm-right">{t.trades - t.wins}</td>
      <td className="tm-right">{rupees(t.gross_inr)}</td>
      <td className="tm-right tm-dim">{rupees(t.charges_inr)}</td>
      <td className="tm-right">{bold ? <strong>{rupees(t.net_inr)}</strong> : rupees(t.net_inr)}</td>
    </tr>
  )

  return (
    <Card
      title="Finished trades by period"
      sub="The same trades as the history above, grouped by the day they were sold"
      action={
        <button type="button" className="tm-link" data-testid="paper-report-download" disabled={busy || !enabled} onClick={download}>
          {busy ? 'Preparing…' : 'Download as a spreadsheet'}
        </button>
      }
    >
      <div className="tm-toolbar">
        <Seg
          small
          options={(['day', 'month', 'quarter', 'cquarter', 'fy'] as const).map((id) => ({ id, label: PERIOD_LABEL[id] }))}
          active={range === 'custom' ? period : period === 'custom' ? 'month' : period}
          onChange={(id) => setPeriod(id)}
        />
        <label>Dates{' '}
          <select className="tm-select" data-testid="paper-report-range" value={range} onChange={(e) => setRange(e.target.value as Range)}>
            <option value="all">All my trades</option>
            <option value="fy">One financial year</option>
            <option value="cq">One calendar quarter</option>
            <option value="custom">My own dates</option>
          </select>
        </label>
        {range === 'fy' && (
          <select className="tm-select" data-testid="paper-report-fy" value={fy} onChange={(e) => setFy(Number(e.target.value))}>
            {fyChoices(new Date()).map((y) => <option key={y} value={y}>{fyLabel(y)}</option>)}
          </select>
        )}
        {range === 'cq' && (
          <select className="tm-select" data-testid="paper-report-cq" value={cq} onChange={(e) => setCq(e.target.value)}>
            {calendarQuarterChoices(new Date()).map((c) => <option key={c} value={c}>{calendarQuarterLabel(c)}</option>)}
          </select>
        )}
        {range === 'custom' && (
          <>
            <label>From <input type="date" className="tm-select" value={since} onChange={(e) => setSince(e.target.value)} /></label>
            <label>To <input type="date" className="tm-select" value={until} onChange={(e) => setUntil(e.target.value)} /></label>
          </>
        )}
        <label>Stock{' '}
          <select className="tm-select" data-testid="paper-report-stock" value={securityId ?? ''} onChange={(e) => setSecurityId(e.target.value ? Number(e.target.value) : undefined)}>
            <option value="">All stocks</option>
            {stocks.map(([id, symbol]) => <option key={id} value={id}>{symbol}</option>)}
          </select>
        </label>
        <label>Plan length{' '}
          <select className="tm-select" data-testid="paper-report-horizon" value={horizon ?? ''} onChange={(e) => setHorizon(e.target.value ? Number(e.target.value) : undefined)}>
            <option value="">Any</option>
            {[5, 10, 15].map((h) => <option key={h} value={h}>{h} days</option>)}
          </select>
        </label>
      </div>
      {customProblem && <p className="tm-warn" data-testid="paper-report-problem">{customProblem}</p>}
      {fileError && <p className="tm-warn">The file could not be prepared. Try again.</p>}
      {enabled && <QueryNotice q={q} what="the report" />}
      {report && (
        <>
          <p className="tm-dim" data-testid="paper-report-fynote">{report.financial_year_note}</p>
          {report.totals.trades === 0 ? (
            <p className="tm-dim" data-testid="paper-report-empty">No finished trades match these choices.</p>
          ) : (
            <div className="tm-table-wrap" tabIndex={0} role="region" aria-label="Table, scroll sideways to see more">
              <table className="tm-table" data-testid="paper-report-table">
                <thead><tr>{head.map((h) => <th key={h} className={h === 'Period' ? '' : 'tm-right'}>{h}</th>)}</tr></thead>
                <tbody>
                  {report.periods.map((p) => line(p.label, p))}
                  {line('All of these', report.totals, true)}
                </tbody>
              </table>
            </div>
          )}
          {report.totals.net_differs_from_stored > 0 && (
            <p className="tm-warn">{report.totals.net_differs_from_stored} trade(s) stored a result that differs from before-costs minus costs; the table uses before-costs minus costs.</p>
          )}
          <details>
            <summary>How these figures are worked out</summary>
            <ul>
              {Object.values(report.definitions).map((d) => <li key={d}>{d}</li>)}
              <li>{NOT_RECORDED_NOTE}</li>
              <li>The file holds every one of these trades and ends with the same totals.</li>
            </ul>
          </details>
          {report.rows_truncated && (
            <p className="tm-dim" data-testid="paper-report-truncated">Showing the latest {report.rows.length} of {report.rows_total} trades in the file.</p>
          )}
        </>
      )}
    </Card>
  )
}
