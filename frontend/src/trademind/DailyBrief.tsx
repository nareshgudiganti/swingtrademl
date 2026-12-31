// #319 groundwork: owner-only "AI daily brief" card on Today. Three plain sentences from data the app already has.
// Display only; reads existing endpoints (latest run, /brain/changes, my watchlist).

import { useQuery } from '@tanstack/react-query'

import { api } from '../api/client'
import type { BrainRun } from '../api/types'
import { useChanges } from './changes'
import { dailyBrief, type BriefInput } from './briefSentences'
import { blockedByLimits } from './emptyReasons'
import { ideasFrom } from './live'
import { ideaCounts } from './today/TodayIdeas'

export function DailyBriefView({ sentences }: { sentences: string[] }) {
  return (
    <section className="tm-card" style={{ padding: '0.9rem' }} aria-label="Daily brief" data-testid="daily-brief">
      <h3 style={{ marginTop: 0 }}>Daily brief</h3>
      {sentences.map((s) => (
        <p key={s} style={{ margin: '0.25rem 0' }}>
          {s}
        </p>
      ))}
      <p className="tm-dim" style={{ margin: '0.3rem 0 0', fontSize: '0.75rem' }}>
        Put together from what the app already knows today. Nothing here is advice.
      </p>
    </section>
  )
}

/** Owner only: renders nothing for anyone else. */
export function DailyBrief({ run, owner }: { run: BrainRun; owner: boolean }) {
  const changes = useChanges(owner ? run.run_id : undefined)
  const wl = useQuery({ queryKey: ['myWatchlist'], queryFn: api.myWatchlist, enabled: owner, retry: false, staleTime: 60_000 })
  if (!owner) return null
  const ideas = ideasFrom(run)
  const input: BriefInput = {
    mode: run.banner.mode,
    reason: run.banner.headline ?? null,
    at: run.as_of,
    ideasTotal: ideas.length,
    buys: ideaCounts(run).TRADE,
    heldBack: blockedByLimits(ideas)?.total ?? 0,
    changes: changes.data,
    watchlist: wl.data ? wl.data.items.filter((x) => !x.removed_at).map((x) => x.symbol) : null,
  }
  return <DailyBriefView sentences={dailyBrief(input)} />
}
