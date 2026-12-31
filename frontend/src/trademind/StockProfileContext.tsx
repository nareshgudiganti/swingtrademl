// #390 item 5 on screen: short plain-English lines at the top of a stock's profile: the market mood of the
// last nightly Brain run (with a stricter newer daytime check, if any) and the sector.
// Display only: the words come from the stored run (market_context, sector). A missing block says so; nothing is guessed.

import type { IntelMarketContext, IntelSectorContext } from '../api/stockIntelligence'
import { DaytimeWarning, moodSentence } from './marketMood'

/** The mood of the last nightly run, always with its date and time: it is not the live market. */
export function marketLine(m: IntelMarketContext | null | undefined): string {
  if (!m) return 'Market mood: not available.'
  if (m.status === 'no_run') return 'Market mood: no nightly Brain run is on record yet.'
  return moodSentence({ mode: m.mode, at: m.run_at ?? m.run_date, reason: m.reason })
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
      <DaytimeWarning check={market?.stricter_daytime_check} testid="profile-daytime-warning" />
      <p style={{ margin: '0.2rem 0' }} data-testid="profile-sector">
        {sectorLine(sector)}
      </p>
    </div>
  )
}
