// V2-M02-T04 D2: the shape of /brain/observatory/evidence-report and its plain-English words. Text only:
// nothing here fills a gap, repairs a record or decides anything.

export interface EvidenceTrace {
  table: string
  key: string | number | null
  time: string | null
  time_kind: string
  [k: string]: unknown
}

export interface EvidenceReportSource {
  source: string
  state: string
  as_of: string | null
  detail: string
  trace: EvidenceTrace[]
}

export interface EvidenceContradiction {
  kind: string
  between: string
  horizon_days: number | null
  ledger_score: number | null
  other_score: number | null
  detail: string
}

export interface EvidenceReportData {
  security_id: number
  session_date: string
  horizon_days: number | null
  as_known_at: string | null
  basis: string
  sources: EvidenceReportSource[]
  contradictions: EvidenceContradiction[]
  skipped_comparisons: string[]
}

export const NOT_RECORDED = 'Not recorded'

/** The four stored states, in plain words. An unknown word is shown as "Could not be checked", never as a pass. */
export const STATE_TEXT: Record<string, string> = {
  present: 'Recorded',
  missing: 'Not recorded',
  stale: 'Out of date',
  unavailable: 'Could not be checked',
}

export const stateText = (state: string): string => STATE_TEXT[state] ?? 'Could not be checked'

export const SOURCE_TEXT: Record<string, string> = {
  ledger: 'Saved score history',
  brain_decision: "The brain's decision",
  horizon_record: "The stock's saved score for this time frame",
  daily_bar: "The day's price record",
  watchlist_snapshot: "The day's watchlist",
}

export const sourceText = (source: string): string => SOURCE_TEXT[source] ?? source.replace(/_/g, ' ')

export const CONTRADICTION_TEXT: Record<string, string> = {
  value_differs: 'Two saved scores disagree',
  missing_trail_point: 'A score is missing from the history',
  missing_ledger_row_for_headline: 'A shown score has no saved copy',
  revisions_differ: 'Two saved versions of the same score disagree',
}

export const contradictionText = (kind: string): string => CONTRADICTION_TEXT[kind] ?? 'Two saved records disagree'

export const orNotRecorded = (v: string | null | undefined): string => (v === null || v === undefined || v === '' ? NOT_RECORDED : v)

/** A stored time, shown in India time. The raw stored text is returned when it cannot be read as a date. */
export function timeText(v: string | null | undefined): string {
  if (!v) return NOT_RECORDED
  const d = new Date(v)
  if (Number.isNaN(d.getTime())) return v
  const parts = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Asia/Kolkata', day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false,
  }).format(d)
  return `${parts} IST`
}
