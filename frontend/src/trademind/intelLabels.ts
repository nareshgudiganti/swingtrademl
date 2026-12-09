// Plain-English words for the shared stock intelligence read (#390). Labels only: no decision logic here.
// Used by Stock Details, Daily Scan, Discover, Portfolio, Groww Tracker, Reports and Observatory so every screen
// says the same thing. Horizons are never merged; unvalidated research is never actionable.

import type { EvidenceStatus, IntelHorizon, IntelRecord, LifecycleState } from '../api/stockIntelligence'

export const INTEL_HORIZONS: IntelHorizon[] = [5, 10, 15]

export function horizonTitle(h: IntelHorizon | number): string {
  return `${h}-day`
}

export const EVIDENCE_TEXT: Record<EvidenceStatus, string> = {
  missing: 'No proof on record',
  insufficient: 'Too little history to judge',
  unvalidated: 'Tested, not proven',
  available: 'Proven on past data',
}

export const LIFECYCLE_TEXT: Record<LifecycleState, string> = {
  created: 'New today',
  pending: 'Waiting for the first trading day',
  in_progress: 'Being tracked',
  completed: 'Finished',
  outcome_recorded: 'Result saved',
  insufficient: 'Cannot be judged (missing prices)',
  missing_evidence: 'No model answer',
}

const shortDate = (iso: string) =>
  new Date(`${iso}T00:00:00`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })

/** One short line under a record: never says "buy" for anything that is not actionable, and never for a stale record
 *  (its window is over): that shows its date and "old result" instead. */
export function recordBadge(
  r: Pick<IntelRecord, 'actionable' | 'research_only' | 'evidence_status'> & Partial<Pick<IntelRecord, 'stale' | 'session_date'>>,
): string {
  if (r.stale) return r.session_date ? `${shortDate(r.session_date)} · old result` : 'Old result'
  if (r.actionable) return 'Recommendation'
  if (r.research_only) return 'Research only, not advice'
  return r.evidence_status === 'available' ? 'Not advice' : 'Experiment, not advice'
}

/** The read is owner-only today: a 403 means "not available to you", never an error banner. */
export function isNotAvailable(err: unknown): boolean {
  const status = (err as { status?: unknown } | null)?.status
  return status === 403 || status === 401
}
