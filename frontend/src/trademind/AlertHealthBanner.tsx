// #516: a banner at the top of the new look, owner only, when an urgent Telegram alert did not reach the phone.
// Reads GET /admin/alert-health (read only). "Got it" hides the alerts shown, in this browser only; a new failure
// brings the banner back. It also goes away by itself when a retry gets through or the failure is a day old.
// Plain English only: never the message, token, chat id or an HTTP code. Rules: alertHealthRules.ts.

import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'

import './alertHealth.css'
import { api } from '../api/client'
import { bannerFor, loadAcks, pruneAcks, saveAcks, type Banner } from './alertHealthRules'

const store = (): Storage | null => (typeof localStorage === 'undefined' ? null : localStorage)

export function AlertHealthBannerView({ banner, onAck }: { banner: Banner | null; onAck: () => void }) {
  if (!banner) return null
  return (
    <div className="tmn-alerthealth" role="alert" data-testid="alert-health-banner">
      <span className="tmn-alerthealth-icon" aria-hidden="true">
        !
      </span>
      <div className="tmn-alerthealth-body">
        <strong>{banner.headline}</strong>
        <ul>
          {banner.lines.map((l, i) => (
            <li key={banner.ids[i]}>{l}</li>
          ))}
        </ul>
        <span className="tmn-alerthealth-hint">
          Check your phone and the market yourself until alerts work again. Details are in{' '}
          <Link to="/trademind/admin">Admin</Link>.
        </span>
      </div>
      <button type="button" className="tm-btn tm-btn-ghost" onClick={onAck} data-testid="alert-health-ack">
        Got it
      </button>
    </div>
  )
}

export default function AlertHealthBanner({ enabled }: { enabled: boolean }) {
  const q = useQuery({
    queryKey: ['adminAlertHealth'],
    queryFn: api.adminAlertHealth,
    enabled,
    retry: false,
    refetchInterval: 5 * 60_000,
    staleTime: 60_000,
  })
  const [acked, setAcked] = useState<Set<string>>(() => {
    const s = store()
    return s ? loadAcks(s) : new Set()
  })
  const rows = q.data?.needs_attention

  // Forget acknowledgements for alerts that recovered or aged out, so the stored list stays small.
  useEffect(() => {
    if (!rows) return
    const pruned = pruneAcks(acked, rows)
    if (pruned.size !== acked.size) {
      setAcked(pruned)
      const s = store()
      if (s) saveAcks(s, pruned)
    }
  }, [rows, acked])

  // A failed or refused read shows nothing: the banner must never invent a problem.
  if (!enabled || !rows) return null
  const banner = bannerFor(rows, acked)
  const ack = () => {
    if (!banner) return
    const next = new Set([...acked, ...banner.ids])
    setAcked(next)
    const s = store()
    if (s) saveAcks(s, next)
  }
  return <AlertHealthBannerView banner={banner} onAck={ack} />
}
