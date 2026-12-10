// D24: the stock profile's plain states, for the owner and for members alike, whenever the read carries `states`.
// Stored facts only, never filled in: a score that is not on file says "Not available", never 0; coverage "unknown"
// shows nothing; the stale line names the latest price date. "Not covered" uses the same wording as the member data
// checks (#876). Nothing here says how stocks are chosen.

import type { IntelProfileStates, StockIntelligenceDetail } from '../api/stockIntelligence'
import { scorePoints } from './scoreText'

const shortDate = (iso: string) =>
  new Date(`${iso}T00:00:00`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })

export function stateLines(
  states: IntelProfileStates,
  latestBar: string | null | undefined,
  score5: number | null | undefined,
): { key: string; text: string }[] {
  const out: { key: string; text: string }[] = [{ key: 'resolved', text: 'This stock is on the supported list.' }]
  if (states.coverage === 'covered') out.push({ key: 'coverage', text: 'This stock is covered.' })
  if (states.coverage === 'not_covered') out.push({ key: 'coverage', text: 'This stock is not covered.' })
  const pts = scorePoints(score5)
  out.push({
    key: 'score',
    text:
      states.score === 'available' && pts != null
        ? `A 5-day score is on file: ${pts} out of 100 (a ranking number, not a chance of profit).`
        : 'No 5-day score is on file for this stock. Not available.',
  })
  const on = latestBar ? shortDate(latestBar) : null
  out.push({
    key: 'freshness',
    text:
      states.freshness === 'fresh'
        ? `Prices are up to date${on ? ` (latest: ${on})` : ''}.`
        : states.freshness === 'stale'
          ? `Prices are out of date${on ? `: the latest on file is ${on}` : ''}.`
          : 'No prices are on file for this stock.',
  })
  return out
}

export function StockProfileStates({ detail }: { detail: StockIntelligenceDetail }) {
  if (!detail.states) return null
  const lines = stateLines(detail.states, detail.context?.latest_bar_date, detail.horizons['5']?.latest?.score)
  return (
    <section data-testid="profile-states" style={{ margin: '0.7rem 0' }}>
      <h4 style={{ margin: 0 }}>What is on file</h4>
      <ul style={{ margin: '0.2rem 0', paddingLeft: '1.1rem' }}>
        {lines.map((l) => (
          <li key={l.key} data-testid={`state-${l.key}`}>
            {l.text}
          </li>
        ))}
      </ul>
    </section>
  )
}
