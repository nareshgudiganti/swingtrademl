// #390 INT-03 items 4 and 6 on screen: corporate actions (with the "price history not adjusted" flag and the dividend
// note) and delivery / deals / market-wide FII and DII flows. Display only, from the stored profile read. A missing or
// stale block says so; no zero is ever shown for missing data. FII/DII are labelled "market-wide": not about this stock.

import type { IntelCorporateActions, IntelFlows } from '../api/stockIntelligence'
import { unadjustedSentence } from './splitText'

const shortDate = (iso: string) =>
  new Date(`${iso}T00:00:00`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })

const KIND: Record<string, string> = { split: 'Stock split', bonus: 'Bonus shares', dividend: 'Dividend', rights: 'Rights issue', demerger: 'Demerger', amalgamation: 'Merger', consolidation: 'Share consolidation' }
const kindWord = (k: string) => KIND[k] ?? 'Other action'

export function CorporateActionsBlock({ ca }: { ca: IntelCorporateActions | null | undefined }) {
  if (!ca) return <p className="tm-dim" data-testid="ca-missing">Company actions: not available.</p>
  return (
    <div data-testid="corp-actions">
      <h5 style={{ margin: '0.3rem 0 0.1rem' }}>Company actions</h5>
      {ca.status === 'no_symbol' ? (
        <p className="tm-dim">Company actions: not available for this stock.</p>
      ) : ca.items.length === 0 ? (
        <p className="tm-dim">No recent or upcoming company actions on record.</p>
      ) : (
        <ul style={{ margin: '0.1rem 0', paddingLeft: '1.1rem' }}>
          {ca.items.map((i) => (
            <li key={`${i.kind}${i.ex_date}`}>
              {i.when === 'upcoming' ? 'Coming up' : 'Recent'}: {kindWord(i.kind)}
              {i.ratio_label ? ` (${i.ratio_label})` : ''}, from {shortDate(i.ex_date)}.
            </li>
          ))}
        </ul>
      )}
      {ca.price_history_flags.map((f) => (
        <p key={`${f.kind}${f.ex_date}`} style={{ margin: '0.2rem 0' }} data-testid="ca-unadjusted">
          <b>{unadjustedSentence(f.kind, f.ex_date)}</b> <span className="tm-dim">{f.note}</span>
        </p>
      ))}
      {ca.price_history_status === 'unknown' && (
        <p className="tm-dim" data-testid="ca-flag-unknown">Whether the price history needs a split adjustment could not be checked.</p>
      )}
      <p className="tm-dim" style={{ margin: '0.2rem 0', fontSize: '0.8rem' }}>{ca.dividend_note}</p>
    </div>
  )
}

const crore = (v: number | null) => (v == null ? 'not available' : `${v < 0 ? 'sold' : 'bought'} ₹${Math.abs(v).toLocaleString('en-IN', { maximumFractionDigits: 0 })} crore net`)
const stale = (s: string) => (s === 'stale' ? ' (older data: the feed is behind)' : '')

export function FlowsBlock({ flows }: { flows: IntelFlows | null | undefined }) {
  if (!flows) return <p className="tm-dim" data-testid="flows-missing">Delivery, big deals and investor flows: not available.</p>
  const d = flows.delivery
  const dl = flows.deals
  const inst = flows.institutional
  return (
    <div data-testid="flows">
      <h5 style={{ margin: '0.3rem 0 0.1rem' }}>Who is buying</h5>
      <p style={{ margin: '0.2rem 0' }} data-testid="flows-delivery">
        {d.status === 'missing' || d.status === 'no_symbol' || !d.latest
          ? 'Delivery: not available for this stock.'
          : `Delivery: ${Math.round(d.latest.delivery_pct)}% of shares traded on ${shortDate(d.latest.date)} were kept by buyers rather than sold on the same day${d.average_pct != null ? ` (about ${Math.round(d.average_pct)}% on average lately)` : ''}.${stale(d.status)}`}
      </p>
      <p style={{ margin: '0.2rem 0' }} data-testid="flows-deals">
        {dl.status === 'no_symbol'
          ? 'Big deals: not available for this stock.'
          : dl.status === 'none_in_window'
            ? dl.feed_status === 'missing'
              ? 'Big deals: the deals feed has no data yet, so this is not a "none".'
              : `Big deals: none reported in the last ${dl.window_days ?? 14} days.${stale(dl.feed_status ?? '')}`
            : `Big deals: ${dl.count} in the last ${dl.window_days ?? 14} days${dl.deals?.[0] ? `, latest on ${shortDate(dl.deals[0].date)} (${dl.deals[0].side === 'BUY' ? 'bought' : 'sold'} ${dl.deals[0].quantity.toLocaleString('en-IN')} shares)` : ''}.`}
      </p>
      <p style={{ margin: '0.2rem 0' }} data-testid="flows-institutional">
        {inst.status === 'missing' || inst.days.length === 0
          ? 'Market-wide investors: not available.'
          : `Market-wide, not this stock (${shortDate(inst.days[0]!.date)}): foreign investors ${crore(inst.days[0]!.fii_net_cr)}, Indian institutions ${crore(inst.days[0]!.dii_net_cr)}.${stale(inst.status)}`}
      </p>
    </div>
  )
}
