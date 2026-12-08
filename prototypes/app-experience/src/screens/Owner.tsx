// 11. Admin, 12. Settings and account, and the in-app screen inventory. Admin is read-only here: every switch shows
// its state and who can change it; nothing changes. The delete-account flow is a mock that does nothing.

import { useState } from 'react'

import { CENTRAL } from '../intel/central'
import { canSee, ROLE_LABEL, SCREENS } from '../intel/roles'
import { PLAN } from '../intel/select'
import type { Role } from '../intel/types'
import { Card, Headline, Nav, useProto } from '../ui'

const FEED = { fresh: 'green', late: 'amber', failed: 'red' } as const
const JOB = { ok: 'green', failed: 'red', skipped: 'blue' } as const

export function Admin() {
  const late = CENTRAL.feeds.filter((f) => f.state !== 'fresh')
  return (
    <div className="pm-page">
      <Headline sub="Read only in this prototype. Every switch shows who can change it.">
        {late.length === 0 ? 'All data arrived on time.' : `${late.length} data ${late.length === 1 ? 'source needs' : 'sources need'} a look.`}
      </Headline>
      <div className="pm-grid2">
        <Card title="Data sources">
          <ul className="pm-list pm-list-stack">
            {CENTRAL.feeds.map((f) => (
              <li key={f.source}>
                <span><strong>{f.source[0]!.toUpperCase() + f.source.slice(1)}</strong> <span className={`tm-tag tm-tag-${FEED[f.state]}`}>{f.state}</span></span>
                <span className="pm-sub">Last good {f.last_ok} · expected {f.expected_by}</span>
                <span className="pm-sub">{f.covers}</span>
              </li>
            ))}
          </ul>
        </Card>
        <Card title="Scheduled jobs (last run)">
          <ul className="pm-list pm-list-stack">
            {CENTRAL.jobs.map((j) => (
              <li key={j.job}>
                <span><strong>{j.plain}</strong> <span className={`tm-tag tm-tag-${JOB[j.result]}`}>{j.result}</span></span>
                <span className="pm-sub">{j.last_run} · {j.note}</span>
              </li>
            ))}
          </ul>
        </Card>
      </div>
      <div className="pm-grid2">
        <Card title="Switches" sub="State only. Changing one is a separate, audited owner action.">
          <ul className="pm-list">
            {CENTRAL.switches.map((s) => (
              <li key={s.id}>
                <span>{s.label}</span>
                <span className={`tm-tag tm-tag-${s.on ? 'green' : 'red'}`}>{s.on ? 'On' : 'Off'}</span>
                <span className="pm-sub">{s.who_can_change}</span>
              </li>
            ))}
          </ul>
        </Card>
        <Card title="People and plans">
          <table className="tm-table pm-table">
            <thead><tr><th>Person</th><th>Plan</th><th>Joined</th><th>Sees</th></tr></thead>
            <tbody>
              {CENTRAL.people.map((p) => (
                <tr key={p.user}>
                  <td>{p.display}</td><td>{p.plan}</td><td>{p.joined}</td>
                  <td className="pm-sub">{SCREENS.filter((s) => s.inMenu && canSee(p.user, s.id)).length} screens</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      </div>
      <Card title="Recent changes (audit)">
        <ul className="pm-list pm-list-stack">
          {CENTRAL.audit.map((a) => (
            <li key={a.at}><span><strong>{a.at}</strong> · {a.who}</span><span className="pm-sub">{a.what}</span></li>
          ))}
        </ul>
      </Card>
    </div>
  )
}

export function Settings() {
  const { role } = useProto()
  const me = CENTRAL.people.find((p) => p.user === role)!
  const [quiet, setQuiet] = useState(true)
  const [deleting, setDeleting] = useState(false)
  return (
    <div className="pm-page">
      <Headline sub="Your account. Changes here stay in this browser tab: the prototype saves nothing.">Settings and account</Headline>
      <div className="pm-grid2">
        <Card title="Profile">
          <dl className="tm-dl pm-dl">
            <dt>Name</dt><dd>{me.display}</dd>
            <dt>Plan</dt><dd>{me.plan}</dd>
            <dt>Member since</dt><dd>{me.joined}</dd>
            <dt>Money mode</dt><dd><span className="tm-tag tm-tag-green">Practice (paper) only</span></dd>
          </dl>
        </Card>
        <Card title="Alerts">
          <label className="pm-check"><input type="checkbox" checked={quiet} onChange={(e) => setQuiet(e.target.checked)} /> Quiet hours 22:00–07:00 IST</label>
          <p className="pm-sub">Urgent alerts (a holding hits its stop) still come through in quiet hours.</p>
        </Card>
      </div>
      <div className="pm-grid2">
        <Card title="The trading plan" sub="Set by the owner. Shown here so every screen explains the same rules.">
          <ul className="tm-bullets">
            <li>Sell half at +{PLAN.half_out_pct}%.</li>
            <li>Sell the rest at +{PLAN.target_pct}%.</li>
            <li>Sell everything at −{PLAN.stop_pct}%.</li>
            <li>Out within {PLAN.max_sessions} trading sessions.</li>
            <li>No new entries if the practice book falls 15% from its peak.</li>
          </ul>
        </Card>
        <Card title="Delete account">
          {!deleting ? (
            <button type="button" className="tm-btn tm-btn-danger pm-btn-sm" onClick={() => setDeleting(true)}>Delete my account…</button>
          ) : (
            <>
              <p>In the real app this asks for your password, emails a confirmation link and waits 7 days before deleting.</p>
              <p className="pm-sub">This prototype does nothing.</p>
              <button type="button" className="tm-btn tm-btn-ghost pm-btn-sm" onClick={() => setDeleting(false)}>Close</button>
            </>
          )}
        </Card>
      </div>
    </div>
  )
}

const ROLES: Role[] = ['owner', 'tester', 'member', 'free']

export function Inventory() {
  return (
    <div className="pm-page">
      <Headline sub="M4 prep for #320. Fictional data only; not connected to the app, its API or any broker.">About this prototype</Headline>
      <Card title="Screens and who sees them">
        <div className="tm-table-wrap">
          <table className="tm-table pm-table">
            <thead><tr><th>Screen</th>{ROLES.map((r) => <th key={r}>{ROLE_LABEL[r]}</th>)}</tr></thead>
            <tbody>
              {SCREENS.filter((s) => s.id !== 'inventory').map((s) => (
                <tr key={s.id}>
                  <td>{s.id === 'stock' ? <Nav to="/stock/1001">Stock details</Nav> : <Nav to={`/${s.id}`}>{s.label}</Nav>}</td>
                  {ROLES.map((r) => <td key={r}>{canSee(r, s.id) ? '✓' : <span className="tm-faint">—</span>}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
      <Card title="Things to try">
        <ul className="tm-bullets">
          <li>Change <strong>As of</strong> at the top: every screen moves to that evening, and nothing after it is shown.</li>
          <li>Pick 26 Nov: the index data was late, so the market says No new trades and Today has no ideas.</li>
          <li>Open <Nav to="/stock/1005">Tidal Ports</Nav>: the Groww file still uses its old symbol TIDALP1, and it still matches.</li>
          <li>Open <Nav to="/stock/1007">Quill Software</Nav> on 4 or 7 Dec: old price, so it cannot be a Trade.</li>
          <li>Open <Nav to="/stock/1008">Nimbus Aero</Nav>: too new to score, so it says why instead of showing a number.</li>
          <li>Switch to <strong>Free plan</strong>: Discover shows 3 stocks, history 3 sessions, and Reports explains why it is locked.</li>
          <li>Switch to <strong>Phone</strong> to see the mobile layout.</li>
        </ul>
      </Card>
    </div>
  )
}
