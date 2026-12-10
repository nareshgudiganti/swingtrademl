// #390 item 5 on screen: two short plain-English lines at the top of a stock's profile, "Market today" and "Sector".
// Display only: the words come from the stored run (market_context, sector). A missing block says so; nothing is guessed.

import type { IntelMarketContext, IntelSectorContext } from '../api/stockIntelligence'

const shortDate = (iso: string) =>
  new Date(`${iso}T00:00:00`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })

const MODE_WORD = { NORMAL: 'normal', DEFENSIVE: 'careful', NO_NEW_TRADES: 'new buys are paused' } as const

const trim = (s: string) => {
  const t = s.trim().replace(/[.!?]+$/, '')
  // "Fewer than..." reads on after "because"; leave acronyms such as "FII" alone.
  return /^[A-Z][a-z]/.test(t) ? t[0]!.toLowerCase() + t.slice(1) : t
}

export function marketLine(m: IntelMarketContext | null | undefined): string {
  if (!m) return 'Market today: not available.'
  if (m.status === 'no_run' || !m.mode) return 'Market today: no Brain run is on record yet.'
  const word = MODE_WORD[m.mode] ?? 'not available'
  const when = m.run_date ? ` (Brain run of ${shortDate(m.run_date)})` : ''
  const why = m.reason && m.reason.trim() ? (m.mode === 'NORMAL' ? `, ${trim(m.reason)}` : `, because ${trim(m.reason)}`) : ''
  return `Market today: ${word}${why}${when}.`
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
      <p style={{ margin: '0.2rem 0' }} data-testid="profile-sector">
        {sectorLine(sector)}
      </p>
    </div>
  )
}
