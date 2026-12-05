// #715 Reports tab: upload the Groww "Stocks P&L" Excel file, then filter your completed trades. Owner only.
// Display only; nothing here places an order.

import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api } from '../api/client'
import type { GrowwPnl } from '../api/types'
import {
  PNL_PERIODS,
  daysHeld,
  filterTrades,
  groupBy,
  summarise,
  toCsv,
  type PnlFilter,
  type PnlKind,
  type PnlResult,
} from './growwPnlRules'
import { fmtBoughtOn, fmtMoney, fmtPct, fmtPrice, fmtRupees, refusalText, signClass } from './trackerRules'

const KEY = ['growwPnl']
const SHOW = 100
type View = 'trade' | 'stock' | 'month'

const istToday = () => new Date(Date.now() + 5.5 * 3600 * 1000).toISOString().slice(0, 10)

function Chips<T extends string>({ value, onPick, items, label }: {
  value: T
  onPick: (v: T) => void
  items: { id: T; label: string }[]
  label: string
}) {
  return (
    <div className="gt-rep-bar" role="group" aria-label={label}>
      {items.map((i) => (
        <button key={i.id} type="button" className="gt-chip" aria-pressed={value === i.id} onClick={() => onPick(i.id)}>
          {i.label}
        </button>
      ))}
    </div>
  )
}

function Upload({ onDone }: { onDone: () => void }) {
  const [note, setNote] = useState<string | null>(null)
  const m = useMutation({
    mutationFn: (f: File) => api.growwPnlUpload(f),
    onSuccess: (r) => {
      setNote(`Added ${r.added} trades${r.skipped ? `, ${r.skipped} rows could not be read` : ''}.`)
      onDone()
    },
    onError: (e) => setNote(refusalText(e)),
  })
  return (
    <div className="gp-upload">
      <label className="gt-gsync-btn">
        {m.isPending ? 'Reading…' : 'Upload Groww report'}
        <input
          type="file"
          accept=".xlsx"
          hidden
          data-testid="pnl-file"
          onChange={(e) => {
            const f = e.target.files?.[0]
            if (f) m.mutate(f)
            e.target.value = ''
          }}
        />
      </label>
      {note && (
        <span className="tmn-small" role="status">
          {note}
        </span>
      )}
    </div>
  )
}

export function PnlView({ data, today }: { data: GrowwPnl; today: string }) {
  const [f, setF] = useState<PnlFilter>({ period: 'all', from: '', to: '', stock: '', result: 'all', kind: 'all' })
  const [view, setView] = useState<View>('trade')
  const [all, setAll] = useState(false)
  const set = (patch: Partial<PnlFilter>) => setF((old) => ({ ...old, ...patch }))
  const shown = filterTrades(data.trades, f, today)
  const s = summarise(shown, data.trades, data.file)
  const file = data.file!
  const download = () => {
    const url = URL.createObjectURL(new Blob([toCsv(shown)], { type: 'text/csv' }))
    const a = document.createElement('a')
    a.href = url
    a.download = 'groww-trades.csv'
    a.click()
    URL.revokeObjectURL(url)
  }
  const cards: [string, string, string, string?][] = [
    ['Profit before charges', fmtMoney(s.profit), signClass(s.profit)],
    [s.chargesExact ? 'Charges (from Groww)' : 'Charges (estimated share)', s.charges == null ? '—' : fmtRupees(s.charges), ''],
    ['Profit after charges', s.net == null ? '—' : fmtMoney(s.net), signClass(s.net)],
    ['Trades · won', `${s.trades} · ${s.winPct == null ? '—' : `${Math.round(s.winPct)}%`}`, ''],
  ]
  return (
    <>
      <p className="tm-dim tmn-small">
        Report covers {fmtBoughtOn(file.period_start)} to {fmtBoughtOn(file.period_end)}. Sales are counted on the day you
        sold.
      </p>
      <Chips value={f.period} onPick={(period) => set({ period })} items={PNL_PERIODS} label="Period" />
      <div className="gt-rep-bar">
        {f.period === 'custom' && (
          <>
            <label className="tmn-small">
              From <input type="date" value={f.from} onChange={(e) => set({ from: e.target.value })} />
            </label>
            <label className="tmn-small">
              To <input type="date" value={f.to} onChange={(e) => set({ to: e.target.value })} />
            </label>
          </>
        )}
        <input
          type="search"
          className="gp-search"
          placeholder="Search a stock"
          aria-label="Search a stock"
          value={f.stock}
          onChange={(e) => set({ stock: e.target.value })}
        />
        <Chips<PnlResult>
          value={f.result}
          onPick={(result) => set({ result })}
          label="Profit or loss"
          items={[{ id: 'all', label: 'All' }, { id: 'profit', label: 'Profit' }, { id: 'loss', label: 'Loss' }]}
        />
        <Chips<PnlKind>
          value={f.kind}
          onPick={(kind) => set({ kind })}
          label="Type"
          items={[{ id: 'all', label: 'All types' }, { id: 'delivery', label: 'Delivery' }, { id: 'intraday', label: 'Intraday' }]}
        />
      </div>
      <div className="gt-rep-cards" data-testid="pnl-cards">
        {cards.map(([label, value, tone]) => (
          <div key={label} className="gt-rep-card">
            <div className="gt-sum-l">{label}</div>
            <div className={`gt-sum-v num ${tone}`}>{value}</div>
          </div>
        ))}
      </div>
      <div className="gp-viewbar">
        <Chips<View>
          value={view}
          onPick={setView}
          label="View"
          items={[{ id: 'trade', label: 'By trade' }, { id: 'stock', label: 'By stock' }, { id: 'month', label: 'By month' }]}
        />
        <button type="button" className="gt-ghost" onClick={download} disabled={!shown.length}>
          Download these
        </button>
      </div>
      {shown.length === 0 ? (
        <p className="tm-dim">No trades match these filters.</p>
      ) : view === 'trade' ? (
        <div className="gs-wrap" role="region" aria-label="Completed trades" tabIndex={0}>
          <table className="gs-table">
            <thead>
              <tr>
                <th scope="col">Stock</th>
                <th scope="col" className="num">Shares</th>
                <th scope="col">Bought</th>
                <th scope="col" className="num">Buy price</th>
                <th scope="col">Sold</th>
                <th scope="col" className="num">Sell price</th>
                <th scope="col" className="num">Days</th>
                <th scope="col" className="num">Profit</th>
              </tr>
            </thead>
            <tbody>
              {(all ? shown : shown.slice(0, SHOW)).map((t, i) => (
                <tr key={`${t.isin}-${t.sell_date}-${i}`}>
                  <th scope="row">
                    {t.name}
                    {t.remark && <div className="gs-sub">{t.remark}</div>}
                  </th>
                  <td className="num">{t.quantity.toLocaleString('en-IN')}</td>
                  <td>{t.buy_date ? fmtBoughtOn(t.buy_date) : '—'}</td>
                  <td className="num">{fmtPrice(t.buy_price)}</td>
                  <td>{fmtBoughtOn(t.sell_date)}</td>
                  <td className="num">{fmtPrice(t.sell_price)}</td>
                  <td className="num">{daysHeld(t) ?? '—'}</td>
                  <td className={`num ${signClass(t.pnl)}`}>
                    {fmtMoney(t.pnl)}{' '}
                    <span className="gs-sub-inline">{t.buy_value > 0 ? fmtPct((t.pnl / t.buy_value) * 100) : ''}</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="gs-wrap" role="region" aria-label="Totals" tabIndex={0}>
          <table className="gs-table">
            <thead>
              <tr>
                <th scope="col">{view === 'stock' ? 'Stock' : 'Month sold'}</th>
                <th scope="col" className="num">Trades</th>
                <th scope="col" className="num">Shares</th>
                <th scope="col" className="num">Bought for</th>
                <th scope="col" className="num">Profit</th>
              </tr>
            </thead>
            <tbody>
              {groupBy(shown, view).map((g) => (
                <tr key={g.key}>
                  <th scope="row">{g.label}</th>
                  <td className="num">{g.trades}</td>
                  <td className="num">{g.quantity.toLocaleString('en-IN')}</td>
                  <td className="num">{fmtRupees(g.buy)}</td>
                  <td className={`num ${signClass(g.pnl)}`}>{fmtMoney(g.pnl)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {view === 'trade' && shown.length > SHOW && (
        <button type="button" className="gt-ghost" onClick={() => setAll(!all)}>
          {all ? 'Show fewer' : `Show all ${shown.length}`}
        </button>
      )}
    </>
  )
}

export function GrowwPnlReports() {
  const client = useQueryClient()
  const q = useQuery({ queryKey: KEY, queryFn: api.growwPnl, retry: false })
  const reload = () => void client.invalidateQueries({ queryKey: KEY })
  return (
    <section className="gp" aria-label="Reports" data-testid="groww-pnl">
      <Upload onDone={reload} />
      {q.isPending && <p className="tm-dim">Loading your report…</p>}
      {q.isError && <p className="tm-neg" role="alert">Could not load your report. Try again in a moment.</p>}
      {q.data && !q.data.file && (
        <p className="tm-dim">
          No report yet. In Groww open Reports, download the Stocks P&amp;L report (Excel), then upload it here.
        </p>
      )}
      {q.data?.file && <PnlView data={q.data} today={istToday()} />}
    </section>
  )
}
