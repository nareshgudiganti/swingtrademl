// 6. Portfolio (fictional practice book) and 7. Groww Tracker (mock import). No order, sell or sync button exists:
// the prototype only reads. Every number comes from the same closes the stock pages show.

import { useState } from 'react'

import { CENTRAL } from '../intel/central'
import { PLAN, portfolio, rowFor, security } from '../intel/select'
import type { BrokerHolding, HoldingWord } from '../intel/types'
import { Card, day, Empty, Headline, HoldWord, inr, LineChart, pct, StockLink, Tile, tone, useProto } from '../ui'

const REASON = { target: 'Reached +8% target', stop: 'Hit −4% stop', time: '15 sessions passed' } as const

export function Portfolio() {
  const { role, asOf } = useProto()
  const b = portfolio(role, asOf)
  const total = b.value - CENTRAL.starting_cash
  return (
    <div className="pm-page">
      <Headline sub="Practice money only (invented ₹10,00,000). One definition of profit: sold parts are realised, held parts are unrealised, both at the day's close.">
        Practice book {total >= 0 ? 'up' : 'down'} {inr(Math.abs(total))} ({pct((total / CENTRAL.starting_cash) * 100, 2)})
      </Headline>
      <div className="tmn-tiles tmn-tiles-4 pm-tiles">
        <Tile label="Value" value={inr(b.value)} />
        <Tile label="Cash" value={inr(b.cash)} />
        <Tile label="Realised" value={inr(b.realised)} toneClass={tone(b.realised)} />
        <Tile label="Unrealised" value={inr(b.unrealised)} toneClass={tone(b.unrealised)} />
      </div>
      <Card title="Open practice positions" sub={`Plan: sell half at +${PLAN.half_out_pct}%, all at +${PLAN.target_pct}%, stop at −${PLAN.stop_pct}%, out within ${PLAN.max_sessions} sessions.`}>
        {b.open.length === 0 ? (
          <Empty title="No open practice positions">{b.closed.length === 0 ? 'This account has not made a practice trade yet.' : 'Everything has been closed.'}</Empty>
        ) : (
          <div className="tm-table-wrap">
            <table className="tm-table pm-table">
              <thead><tr><th>Stock</th><th>What to do</th><th>Bought</th><th>Now</th><th>Change</th><th>Plan progress</th></tr></thead>
              <tbody>
                {b.open.map((p) => (
                  <tr key={p.id}>
                    <td><StockLink id={p.security_id} /></td>
                    <td><HoldWord w={p.word} /><div className="pm-sub">{p.word_why}</div></td>
                    <td>{inr(p.entry_price, 2)}<div className="pm-sub">{day(p.entry_session)} · {p.qty} shares</div></td>
                    <td>{inr(p.price, 2)}</td>
                    <td className={tone(p.return_pct)}>{pct(p.return_pct)}</td>
                    <td>
                      <PlanBar ret={p.return_pct} />
                      <div className="pm-sub">Session {p.sessions_held} of {PLAN.max_sessions}{p.half_out_session ? ` · half sold ${day(p.half_out_session)}` : ''}</div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      <div className="pm-grid2">
        <Card title="Book value over time">
          <LineChart label="Practice book value" points={b.equity.map((e) => ({ x: e.session, y: e.value }))} format={(n) => `₹${(n / 100000).toFixed(2)}L`} />
        </Card>
        <Card title="Closed practice trades">
          {b.closed.length === 0 ? <Empty title="None yet" /> : (
            <ul className="pm-list">
              {b.closed.map((p) => (
                <li key={p.id}>
                  <StockLink id={p.security_id} />
                  <span className={tone(p.return_pct)}>{pct(p.return_pct)}</span>
                  <span className="pm-sub">{REASON[p.exit_reason!]} on {day(p.exit_session!)}</span>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </div>
  )
}

/** Where the return sits between the −4% stop and the +8% target. Text beside it carries the number. */
function PlanBar({ ret }: { ret: number }) {
  const lo = -PLAN.stop_pct
  const hi = PLAN.target_pct
  const at = Math.max(0, Math.min(100, ((ret - lo) / (hi - lo)) * 100))
  const half = ((PLAN.half_out_pct - lo) / (hi - lo)) * 100
  const zero = ((0 - lo) / (hi - lo)) * 100
  return (
    <div className="pm-planbar" role="img" aria-label={`${pct(ret)} between the −4% stop and the +8% target`}>
      <span className="pm-planbar-zero" style={{ left: `${zero}%` }} />
      <span className="pm-planbar-half" style={{ left: `${half}%` }} />
      <span className={`pm-planbar-dot ${ret >= 0 ? 'pos' : 'neg'}`} style={{ left: `${at}%` }} />
    </div>
  )
}

const HOW: Record<BrokerHolding['match']['how'], { text: string; tag: string }> = {
  isin: { text: 'Matched by ISIN', tag: 'green' },
  former_symbol: { text: 'Matched by its old symbol', tag: 'green' },
  name_needs_confirm: { text: 'Name looks like a match: please confirm', tag: 'amber' },
  unmatched: { text: 'Not in our list of stocks', tag: 'red' },
}

function trackerWord(id: number, asOf: string, avg: number): { w: HoldingWord; why: string } {
  const r = rowFor(id, asOf)!
  const ret = r.close ? ((r.close - avg) / avg) * 100 : 0
  if (r.word === 'AVOID') return { w: 'EXIT', why: 'The brain does not like this stock now.' }
  if (r.missing.includes('prices')) return { w: 'MONITOR', why: 'No fresh price, so we cannot check it today.' }
  if (ret <= -PLAN.stop_pct) return { w: 'REDUCE', why: `Down ${Math.abs(ret).toFixed(1)}% from what you paid.` }
  return { w: 'HOLD', why: 'Nothing worrying today.' }
}

export function GrowwTracker() {
  const { asOf } = useProto()
  const [confirmed, setConfirmed] = useState<Set<string>>(new Set())
  const rows = CENTRAL.groww
  return (
    <div className="pm-page">
      <Headline sub={`Mock screen. Last file: ${CENTRAL.groww_imported_at}. Read only: this never connects to a real Groww account.`}>
        Groww Tracker
      </Headline>
      <div className="pm-banner">Each row from the broker file is matched to one TradeMind stock id, even when the broker uses an old symbol or no ISIN.</div>
      <Card>
        <div className="tm-table-wrap">
          <table className="tm-table pm-table">
            <thead><tr><th>In the Groww file</th><th>Matched to</th><th>Your shares</th><th>Today</th></tr></thead>
            <tbody>
              {rows.map((g) => {
                const how = g.match.how === 'name_needs_confirm' && confirmed.has(g.id) ? { text: 'Confirmed by you (this browser only)', tag: 'green' } : HOW[g.match.how]
                const id = g.match.security_id
                const tw = id !== null && (g.match.how !== 'name_needs_confirm' || confirmed.has(g.id)) ? trackerWord(id, asOf, g.avg_price) : null
                const now = id !== null ? rowFor(id, asOf)!.close : null
                return (
                  <tr key={g.id}>
                    <td><strong>{g.broker_name}</strong><div className="pm-sub">{g.broker_symbol}{g.isin ? ` · ${g.isin}` : ' · no ISIN in file'}</div></td>
                    <td>
                      {id !== null ? <StockLink id={id} /> : <span className="tm-dim">—</span>}
                      <div><span className={`tm-tag tm-tag-${how.tag}`}>{how.text}</span></div>
                      {g.match.how === 'name_needs_confirm' && !confirmed.has(g.id) && (
                        <button type="button" className="tm-btn tm-btn-ghost pm-btn-sm" onClick={() => setConfirmed(new Set([...confirmed, g.id]))}>
                          Yes, this is {security(id!).name}
                        </button>
                      )}
                    </td>
                    <td>{g.qty} at {inr(g.avg_price, 2)}{now !== null && <div className={`pm-sub ${tone(now - g.avg_price)}`}>{pct(((now - g.avg_price) / g.avg_price) * 100)} since you bought</div>}</td>
                    <td>{tw ? <><HoldWord w={tw.w} /><div className="pm-sub">{tw.why}</div></> : <span className="pm-sub">{id === null ? 'We do not follow this stock, so there is no read.' : 'Confirm the match first.'}</span>}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  )
}
