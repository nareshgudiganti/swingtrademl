// #517: the Telegram card on the owner's Admin page. When did a message last get through, and which urgent
// alerts failed in the last day (when, what kind, what happened, what Telegram answered). Read only: it shares
// GET /admin/alert-health with the #516 banner and never shows the message, token or chat id.

import { useQuery } from '@tanstack/react-query'

import './alertHealth.css'
import { api } from '../api/client'
import type { AlertHealth } from '../api/types'
import { historyRows, lastSuccessText } from './alertHealthRules'

export function AlertHealthCardView({ data, failed = false, now }: { data: AlertHealth | undefined; failed?: boolean; now: Date }) {
  const last = data ? lastSuccessText(data.last_success_at, now) : null
  const rows = data ? historyRows(data.recent) : []
  return (
    <section className="tmn-card" aria-label="Telegram alerts" data-testid="admin-telegram">
      <div className="tmn-card-head">
        <span className="tmn-card-title">Telegram alerts</span>
        <span className="tmn-small tm-dim">Read only</span>
      </div>
      {failed || !data ? (
        <p className="tm-dim">{failed ? 'Could not read the Telegram record right now.' : 'Loading…'}</p>
      ) : (
        <>
          <div className="tmw3-srow" data-row="last-success">
            <span className="tmw3-grow">
              Last message that got through
              <span className="tmn-small tm-dim tmw3-block">Any message, urgent or routine.</span>
            </span>
            <span className={`tmw3-badge tmw3-badge-${last!.tone}`} data-testid="telegram-last-success">
              {last!.text}
            </span>
          </div>
          {data.email_failed_24h ? (
            <div className="tmw3-srow" data-row="email-failed">
              <span className="tmw3-grow">
                Emails not sent in the last 24 hours
                <span className="tmn-small tm-dim tmw3-block">Sign-in and account emails. The Admin Change log lists each one.</span>
              </span>
              <span className="tmw3-badge tmw3-badge-amber" data-testid="email-failed">
                {data.email_failed_24h}
              </span>
            </div>
          ) : null}
          {rows.length === 0 ? (
            <p className="tm-dim">No Telegram message failed in the last 24 hours.</p>
          ) : (
            <div className="tm-table-wrap">
              <table className="tm-table tmn-alerthealth-table" data-testid="telegram-failures">
                <thead>
                  <tr>
                    <th>When</th>
                    <th>Alert</th>
                    <th>What happened</th>
                    <th>Telegram answered</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.id} data-tone={r.tone}>
                      <td>{r.when}</td>
                      <td>{r.what}</td>
                      <td>
                        <span className={`tmw3-badge tmw3-badge-${r.tone}`}>{r.outcome}</span>
                      </td>
                      <td className="tm-dim">{r.answer}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <p className="tmn-small tm-dim">
            Telegram messages from the last 24 hours. Only urgent alerts are retried automatically and raise the banner; a
            routine message that failed shows once per type, with how many times it failed. Message text is never stored
            or shown.
          </p>
        </>
      )}
    </section>
  )
}

export default function AlertHealthCard() {
  const q = useQuery({ queryKey: ['adminAlertHealth'], queryFn: api.adminAlertHealth, retry: false, staleTime: 60_000, refetchInterval: 5 * 60_000 }) // same as the banner: "x ago" stays fresh
  return <AlertHealthCardView data={q.data} failed={q.isError} now={new Date()} />
}
