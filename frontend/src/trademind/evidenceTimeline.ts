// V2-M02-T05: the shape of /brain/observatory/timeline and its plain-English words. Text only: nothing here
// re-orders, recomputes or fills in an event.
import { timeText } from './evidenceReport'

export interface TimelineEvent {
  session_date: string
  known_at: string | null
  kind: string
  horizon_days: number | null
  source: string
  trace: { table?: string; id?: number; [k: string]: unknown }
  text: string
}

export interface EvidenceTimelineData {
  security_id: number
  symbol: string | null
  basis: string
  book: string
  audience: string
  window: { since: string; until: string }
  truncated: boolean
  events: TimelineEvent[]
  redacted_fields?: string[]
}

const KIND_TEXT: Record<string, string> = {
  research_record: 'Research record',
  score: 'Score',
  score_corrected: 'Score correction',
  brain_assessment: "Brain's view",
  renamed: 'Name change',
}

const SOURCE_TEXT: Record<string, string> = {
  horizon_record: 'Saved research record',
  score_ledger: 'Saved score history',
  brain_horizon_decision: "The brain's saved view",
  symbol_history: 'Symbol history',
}

export const kindText = (kind: string): string => KIND_TEXT[kind] ?? kind.replace(/_/g, ' ')

export const timelineSourceText = (source: string): string => SOURCE_TEXT[source] ?? source.replace(/_/g, ' ')

/** A stored day (YYYY-MM-DD) as "18 Nov 2026"; the stored text when it cannot be read. */
export function dayText(day: string): string {
  const d = new Date(`${day}T00:00:00Z`)
  if (Number.isNaN(d.getTime())) return day
  return new Intl.DateTimeFormat('en-GB', { timeZone: 'UTC', day: '2-digit', month: 'short', year: 'numeric' }).format(d)
}

const PAST = 'as known at '

export function basisText(basis: string): string {
  if (basis === "today's view") return "Today's view"
  return basis.startsWith(PAST) ? `As known at ${timeText(basis.slice(PAST.length))}` : basis
}

/** The date-and-time box holds India time; an empty box means today's view. */
export const cutoffParam = (v: string): string | null => (v ? `${v}:00+05:30` : null)
