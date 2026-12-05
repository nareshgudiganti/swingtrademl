// Owner only: when Groww last synced, a Refresh button, and the banner for a sync that came back empty.
// The server sends `groww` only to the owner; without it nothing is drawn. Display and bookkeeping only.

import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'

import { api } from '../api/client'
import type { GrowwStatus, GrowwSyncResult } from '../api/types'
import { GROWW_MATCH_KEY } from './GrowwMatchingPanel'
import { GROWW_RECONCILE_KEY } from './GrowwReconcilePanel'
import { SYNC_BADGE, fillsText, fmtDayMonth, fmtIstStamp, fmtSyncStamp, refusalText, syncState } from './trackerRules'

export { refusalText }

const TRACKER_KEY = ['myWatchlistTracker']

/** `busy` and `confirm` are neutral notes (not a success, not a failure); `confirm` = the owner has something to OK. */
export type RefreshOutcome = { kind: 'done' | 'failed' | 'busy' | 'confirm'; text: string }

/** Turn the result of a Refresh into what the owner reads. "Already refreshing" is neutral, not a failure. */
export async function runRefresh(sync: () => Promise<GrowwSyncResult>): Promise<RefreshOutcome> {
  try {
    const r = await sync()
    if (r.status === 'failed') return { kind: 'failed', text: 'Groww did not answer' }
    // An empty answer is held back until the owner says "I hold nothing": nothing has been applied yet.
    if (r.status === 'empty_unconfirmed') {
      return { kind: 'confirm', text: 'Groww returned no holdings. It needs your confirmation before anything changes.' }
    }
    if (r.holdings_count == null) return { kind: 'done', text: 'Done.' }
    return { kind: 'done', text: `Done. ${r.holdings_count} ${r.holdings_count === 1 ? 'holding' : 'holdings'} from Groww.` }
  } catch (e) {
    const msg = e instanceof Error ? e.message : ''
    if (/already refreshing/i.test(msg)) return { kind: 'busy', text: 'Already refreshing. Give it a moment.' }
    return { kind: 'failed', text: refusalText(e) }
  }
}

/** Confirm that an empty Groww answer is true. Does nothing without a sync id. */
export function confirmEmptySync(groww: Pick<GrowwStatus, 'last_sync_id'>) {
  return groww.last_sync_id == null ? Promise.resolve(null) : api.growwConfirmEmpty(groww.last_sync_id)
}

export function GrowwSyncStrip({ groww, priceDate }: { groww: GrowwStatus; priceDate: string | null }) {
  const client = useQueryClient()
  const [done, setDone] = useState<string | null>(null)
  const [failed, setFailed] = useState<string | null>(null)
  const reload = () => {
    void client.invalidateQueries({ queryKey: TRACKER_KEY })
    void client.invalidateQueries({ queryKey: GROWW_MATCH_KEY })
    void client.invalidateQueries({ queryKey: GROWW_RECONCILE_KEY })
  }
  const [busy, setBusy] = useState<string | null>(null)
  const sync = useMutation({
    mutationFn: () => runRefresh(api.growwSync),
    onMutate: () => {
      setDone(null)
      setFailed(null)
      setBusy(null)
    },
    onSuccess: (o) => {
      if (o.kind === 'done') setDone(o.text)
      else if (o.kind === 'busy' || o.kind === 'confirm') setBusy(o.text)
      else setFailed(o.text)
      reload()
    },
  })
  const confirmEmpty = useMutation({
    mutationFn: () => confirmEmptySync(groww),
    onSuccess: reload,
    onError: (e) => setFailed(refusalText(e)),
  })

  const synced = fmtIstStamp(groww.last_success_at)
  const syncedWhen = fmtSyncStamp(groww.last_success_at)
  const priced = fmtDayMonth(priceDate)
  const state = syncState(groww, failed !== null)
  const showFail = state === 'failed'
  const facts = fillsText(groww)
  const empty = groww.last_status === 'empty_unconfirmed' && groww.last_sync_id != null

  return (
    <section className={`gt-gsync gt-gsync-${state}`} data-testid="groww-strip" data-sync-state={state} aria-label="Groww sync">
      <div className="gt-gsync-row">
        <span className="gt-gsync-badge" data-testid="groww-sync-badge">
          {SYNC_BADGE[state]}
        </span>
        <span className="gt-gsync-text">
          {state === 'off'
            ? 'Groww sync is not set up yet. The Groww keys are missing on this server.'
            : syncedWhen
              ? `Groww synced ${syncedWhen}${priced ? ` · prices from ${priced} close` : ''}${state === 'old' ? ' · press Refresh for today' : ''}`
              : 'Groww has not synced yet. Press Refresh.'}
        </span>
        {groww.configured && (
          <button
            type="button"
            className="gt-gsync-btn"
            disabled={sync.isPending}
            aria-busy={sync.isPending}
            onClick={() => sync.mutate()}
            data-testid="groww-refresh"
          >
            <span className={`gt-gsync-icon${sync.isPending ? ' spin' : ''}`} aria-hidden="true">
              ⟳
            </span>
            {sync.isPending ? 'Refreshing…' : state === 'failed' ? 'Try again' : 'Refresh'}
          </button>
        )}
        {busy && (
          <span className="tm-dim tmn-small" role="status" data-testid="groww-busy">
            {busy}
          </span>
        )}
        {done && (
          <span className="tm-pos tmn-small" role="status">
            {done}
          </span>
        )}
      </div>
      {state !== 'off' && facts && (
        <p className={`gt-gsync-facts${groww.fills_status === 'failed' ? ' warn' : ''}`} data-testid="groww-facts">
          {facts}
        </p>
      )}
      {showFail && (
        <p className="tm-neg tmn-small" role="alert" data-testid="groww-fail">
          {failed ?? 'The last refresh did not finish'} —{' '}
          {synced ? `showing holdings from ${synced}.` : 'no holdings have come from Groww yet.'}
        </p>
      )}
      {empty && (
        <div className="gt-gsync-empty" data-testid="groww-empty-banner">
          <span>Groww returned no holdings — do you hold nothing?</span>
          <button type="button" className="gt-ghost" disabled={confirmEmpty.isPending} onClick={() => confirmEmpty.mutate()}>
            Confirm
          </button>
        </div>
      )}
    </section>
  )
}
