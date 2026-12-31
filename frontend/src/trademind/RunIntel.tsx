// #390: the same stored brain answer on Portfolio and Reports as on Discover and the stock page.
// Display only (the market mood line is marketMood.tsx): the "why not a TRADE" text is the server's `why_not` list read through `whyNotTrade`. Nothing is worked out
// here, and a missing answer says "not available" instead of a made-up number.

import type { BrainDecision, BrainRun, PositionEntryDecision } from '../api/types'
import { scorePoints } from './scoreText'
import { finalWord } from './live'
import { whyNotTrade } from './whyNotTrade'

/** The run's idea decision for one stock: matched by the permanent id when both sides have one, else by symbol. */
export function runIdeaFor(run: BrainRun | undefined, symbol: string, securityId?: number | null): BrainDecision | null {
  if (!run) return null
  const ideas = run.decisions.filter((d) => d.kind === 'idea')
  if (securityId != null) {
    const byId = ideas.find((d) => d.security_id === securityId)
    if (byId) return byId
  }
  // Symbol fallback ONLY when the caller has no permanent id (or the run's row has none). Needs security_id on the caller's row.
  return ideas.find((d) => d.symbol.toUpperCase() === symbol.toUpperCase() && (securityId == null || d.security_id == null)) ?? null
}

/** The server's first plain reason the stock is not a TRADE tonight; null when it is a TRADE or has no idea answer. */
export function whyNotText(run: BrainRun | undefined, symbol: string, securityId?: number | null): string | null {
  const d = runIdeaFor(run, symbol, securityId)
  if (!d || finalWord(d) === 'TRADE') return null
  return whyNotTrade(d).filter((i) => i.kind !== 'owner_overrule')[0]?.text ?? null
}

/** One quiet line under a stock: why the brain did not make it a TRADE tonight (the server's words). */
export function WhyNotLine({ run, symbol, securityId }: { run: BrainRun | undefined; symbol: string; securityId?: number | null }) {
  if (!run) return null
  const d = runIdeaFor(run, symbol, securityId)
  if (!d) {
    return (
      <div className="tm-dim tmn-small" data-testid={`whynot-${symbol}`}>
        Why not a buy tonight: not available
      </div>
    )
  }
  if (finalWord(d) === 'TRADE') return null
  const text = whyNotText(run, symbol, securityId)
  return (
    <div className="tm-dim tmn-small" data-testid={`whynot-${symbol}`}>
      Why not a buy tonight: {text ?? 'not available'}
    </div>
  )
}

/** The decision as the brain stored it when it chose the stock: word, score, model and WHY at that time. It is a past
 *  record and never replaced by today's score (that is shown separately as "today"). Older server: nothing shown. */
export function EntryDecisionLine({ entry }: { entry: PositionEntryDecision | undefined }) {
  if (!entry) return null
  if (!entry.recorded) {
    return (
      <div className="tm-dim tmn-small" data-testid="entry-decision">
        When chosen: not recorded
      </div>
    )
  }
  const pts = scorePoints(entry.score)
  const why = entry.why_not.map((w) => w.text).join(' ')
  return (
    <div className="tm-dim tmn-small" data-testid="entry-decision">
      When chosen{entry.session ? ` (${entry.session})` : ''}: {entry.word ?? 'word not recorded'}, score {pts ?? 'not available'}, model{' '}
      {entry.model_version ?? 'not recorded'}.{why ? ` Why: ${why}` : ''}
    </div>
  )
}
