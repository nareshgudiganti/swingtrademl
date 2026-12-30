// #390 item 5 on screen: short plain-English lines at the top of a stock's profile: the market mood of the
// last nightly Brain run (with a stricter newer daytime check, if any) and the sector.
// Display only: the words come from the stored run (market_context, sector). A missing block says so; nothing is guessed.

import type { IntelMarketContext, IntelSectorContext } from '../api/stockIntelligence'

const shortDate = (iso: string) =>
  new Date(`${iso}T00:00:00`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' })

const dateTime = (iso: string) => {
  const at = new Date(iso)
  const day = at.toLocaleDateString('en-IN', { timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short', year: 'numeric' })
  const time = at.toLocaleTimeString('en-IN', { timeZone: 'Asia/Kolkata', hour: 'numeric', minute: '2-digit', hour12: true })
  return `${day}, ${time.toLowerCase()} IST`
}

const MODE_WORD = { NORMAL: 'normal', DEFENSIVE: 'careful', NO_NEW_TRADES: 'new buys are paused' } as const

const trim = (s: string) => {
  const t = s.trim().replace(/[.!?]+$/, '')
  // "Fewer than..." reads on after "because"; leave acronyms such as "FII" alone.
  return /^[A-Z][a-z]/.test(t) ? t[0]!.toLowerCase() + t.slice(1) : t
}

const because = (mode: string, reason: string | null) =>
  reason && reason.trim() ? (mode === 'NORMAL' ? `, ${trim(reason)}` : `, because ${trim(reason)}`) : ''

/** The mood of the last nightly run, always with its date and time: it is not the live market. */
export function marketLine(m: IntelMarketContext | null | undefined): string {
  if (!m) return 'Market mood: not available.'
  if (m.status === 'no_run') return 'Market mood: no nightly Brain run is on record yet.'
  const when = m.run_at ? dateTime(m.run_at) : m.run_date ? shortDate(m.run_date) : 'date not available'
  const label = `Market mood at the last nightly Brain decision (${when})`
  if (!m.mode) return `${label}: not recorded.`
  return `${label}: ${MODE_WORD[m.mode] ?? 'not available'}${because(m.mode, m.reason)}. This is not the live market.`
}

/** A newer daytime check that was stricter than the night. Null when there is none. */
export function daytimeWarning(m: IntelMarketContext | null | undefined): string | null {
  const c = m?.stricter_daytime_check
  if (!c) return null
  return `A newer daytime check (${dateTime(c.run_at)}) was stricter: ${MODE_WORD[c.mode] ?? 'not available'}${because(c.mode, c.reason)}.`
}

const ROTATION = { leading: 'leading', improving: 'improving', weakening: 'weakening', lagging: 'lagging' } as const

export function sectorLine(s: IntelSectorContext | null | undefined): string {
  if (!s) return 'Sector: not available.'
  if (s.status === 'no_run') return 'Sector: no Brain run is on record yet.'
  if (s.status === 'no_sector') return 'Sector: No sector.'
  const name = s.name || s.sector || 'its sector'
  if (s.status === 'not_ranked' || s.rank == null) return `Sector: ${name}, not ranked in the latest run.`
  const rank = s.of_total ? `number ${s.rank} of ${s.of_total}` : `number ${s.rank}`
  const place = s.in_top_sectors ? `among the strongest this week (${rank})` : `not among the strongest this week (${rank})`
  const rot = s.rotation && ROTATION[s.rotation] ? `, ${ROTATION[s.rotation]}` : ''
  return `Sector: ${name}, ${place}${rot}.`
}

export function StockProfileContext({
  market,
  sector,
}: {
  market: IntelMarketContext | null | undefined
  sector: IntelSectorContext | null | undefined
}) {
  return (
    <div data-testid="stock-profile-context" style={{ margin: '0.4rem 0' }}>
      <p style={{ margin: '0.2rem 0' }} data-testid="profile-market">
        {marketLine(market)}
      </p>
      {daytimeWarning(market) && (
        <p style={{ margin: '0.2rem 0' }} data-testid="profile-daytime-warning">
          <b>{daytimeWarning(market)}</b>
        </p>
      )}
      <p style={{ margin: '0.2rem 0' }} data-testid="profile-sector">
        {sectorLine(sector)}
      </p>
    </div>
  )
}
