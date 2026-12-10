// What a market-inputs block is, said once and the same everywhere: the numbers are RECONSTRUCTED from the stored
// feeds for one run (the brain did not keep them when it decided), with the run, its time (IST) and, for every
// feed, its source, its latest available date and whether it is missing. Display only.

import type { MarketContext } from '../api/types'
import { formatDateTime } from '../lib/format'

export function MarketContextNote({ ctx }: { ctx: MarketContext }) {
  return (
    <div className="tm-dim" style={{ fontSize: '0.74rem', marginTop: '0.5rem' }} data-testid="market-context-note">
      <p style={{ margin: 0 }} data-testid="market-context-label">
        {ctx.label}. Run {ctx.run_id}, {formatDateTime(ctx.as_of)} IST.
      </p>
      <ul style={{ margin: '0.25rem 0 0', paddingLeft: '1rem' }} data-testid="market-feeds">
        {ctx.feeds.map((f) => (
          <li key={f.feed} data-missing={f.missing}>
            {f.source}: {f.missing ? 'missing' : `latest ${f.latest_date}`}
          </li>
        ))}
      </ul>
    </div>
  )
}
