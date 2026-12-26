// Plain-English words for the shared stock intelligence read (#390). Labels only: no decision logic here.
// Used by Stock Details, Daily Scan, Discover, Portfolio, Groww Tracker, Reports and Observatory so every screen
// says the same thing. Horizons are never merged; unvalidated research is never actionable.

import type { EvidenceStatus, IntelHorizon, IntelRecord, LifecycleState } from '../api/stockIntelligence'
import { validatedModelsFor } from './tradingRules'

export const INTEL_HORIZONS: IntelHorizon[] = [5, 10, 15]

export function horizonTitle(h: IntelHorizon | number): string {
  return `${h}-day`
}

export const EVIDENCE_TEXT: Record<EvidenceStatus, string> = {
  missing: 'No proof on record',
  insufficient: 'Too little history to judge',
  unvalidated: 'Tested, not proven',
  available: 'Measured on past data',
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

const IST_DATE = new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short', year: 'numeric' })
const IST_TIME = new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', hour: 'numeric', minute: '2-digit', hour12: true })

/** "4 Dec 2026, 5:00 pm IST" from a stored timestamp. */
export function istStamp(iso: string): string {
  const d = new Date(iso)
  return `${IST_DATE.format(d)}, ${IST_TIME.format(d)} IST`
}

/** Which model scored a record, under which research settings, and when: three plain lines under a score. A model
 *  is called "validated" only when it is on the served validated list; otherwise it is a research model. A model
 *  that is not in the registry says "Model not recorded". */
export function provenanceLines(
  r: Pick<IntelRecord, 'model' | 'provenance' | 'horizon_days'>,
): string[] {
  const m = r.model
  const named = [m.name, m.version].filter(Boolean).join(' ')
  let model: string
  if (m.role == null) {
    model = named ? `Model not recorded (the record names ${named}, which is not in the model registry)` : 'Model not recorded'
  } else {
    const validated = validatedModelsFor(r.horizon_days).some((v) => v.model_name === m.name && v.model_version === m.version)
    model = `Model: ${named} · ${validated ? 'validated' : 'research model, not validated'} · registry role: ${m.role}`
  }
  const p = r.provenance
  // A member's response carries no research settings at all (the keys are absent): then the line is not shown.
  // The owner's record with nothing stored says "not recorded".
  const settings =
    !('research_config' in p) && !('research_config_sha256' in p)
      ? null
      : p.research_config && p.research_config_sha256
        ? `Research settings: ${p.research_config} (${p.research_config_sha256.slice(0, 8)})`
        : 'Research settings: not recorded'
  const scored = p.scored_at ? `Scored ${istStamp(p.scored_at)}` : 'Scored: time not recorded'
  return [model, ...(settings ? [settings] : []), scored]
}

/** The read is owner-only today: a 403 means "not available to you", never an error banner. */
export function isNotAvailable(err: unknown): boolean {
  const status = (err as { status?: unknown } | null)?.status
  return status === 403 || status === 401
}
