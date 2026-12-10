// Closed paper trades by period, and the file of them (features 6 + 7). Types of `GET /portfolio/paper-report`,
// the query it is asked with, and the plain words around it. Display only: every figure is worked out on the server
// (in whole paise), so the table and the downloaded file add up to the same totals.

export type ReportPeriod = 'day' | 'month' | 'quarter' | 'cquarter' | 'fy' | 'custom'

export interface ReportTotals {
  trades: number
  wins: number
  gross_inr: string
  charges_inr: string
  net_inr: string
  net_differs_from_stored: number
}
export interface ReportPeriodRow extends ReportTotals {
  key: string
  label: string
  first_day: string
  last_day: string
}
export interface ReportRow {
  trade_id: number
  exit_date: string
  symbol: string
  security_id: number | null
  strategy: string | null
  horizon_days: number | null
  shares: number
  gross_inr: string
  charges_inr: string
  net_inr: string
  exit_reason: string | null
  rule_version: string
}
export interface PaperReport {
  period: ReportPeriod
  periods: ReportPeriodRow[]
  totals: ReportTotals
  rows: ReportRow[]
  rows_total: number
  rows_truncated: boolean
  financial_year_note: string
  definitions: Record<string, string>
}

export interface ReportQuery {
  period: ReportPeriod
  /** Start year of an Indian financial year: 2025 means FY 2025-26. Used instead of dates. */
  fy?: number
  /** One calendar quarter, written like 2026-Q1 (January to March 2026). Used instead of dates. */
  calendarQuarter?: string
  since?: string
  until?: string
  securityId?: number
  horizon?: number
}

export const PERIOD_LABEL: Record<ReportPeriod, string> = {
  day: 'By day',
  month: 'By month',
  quarter: 'By quarter',
  cquarter: 'By calendar quarter',
  fy: 'By financial year',
  custom: 'My own dates',
}

/** The financial year (start year) that holds a date: April starts a new one. */
export const fyStartOf = (d: Date) => (d.getMonth() >= 3 ? d.getFullYear() : d.getFullYear() - 1)
export const fyLabel = (startYear: number) => `FY ${startYear}-${String(startYear + 1).slice(2)}`

/** The calendar quarter (like 2026-Q1) that holds a date. */
export const calendarQuarterOf = (d: Date) => `${d.getFullYear()}-Q${Math.floor(d.getMonth() / 3) + 1}`
export const calendarQuarterLabel = (cq: string) => {
  const [year, q] = cq.split('-Q')
  const months = ['Jan-Mar', 'Apr-Jun', 'Jul-Sep', 'Oct-Dec'][Number(q) - 1] ?? ''
  return `Q${q} ${year} (${months})`
}
/** The last few calendar quarters to pick from, newest first. */
export function calendarQuarterChoices(today: Date, count = 8): string[] {
  const index = today.getFullYear() * 4 + Math.floor(today.getMonth() / 3)
  return Array.from({ length: count }, (_, i) => `${Math.floor((index - i) / 4)}-Q${((index - i) % 4) + 1}`)
}

/** The last few financial years to pick from, newest first. */
export function fyChoices(today: Date, count = 6): number[] {
  const first = fyStartOf(today)
  return Array.from({ length: count }, (_, i) => first - i)
}

/** The query parameters for the report and the file: the same filters for both, so they cover the same rows. */
export function reportParams(q: ReportQuery): Record<string, string | number> {
  const p: Record<string, string | number> = { book: 'bot' }
  if (q.fy !== undefined) p.fy = q.fy
  else if (q.calendarQuarter !== undefined) p.calendar_quarter = q.calendarQuarter
  else {
    if (q.since) p.since = q.since
    if (q.until) p.until = q.until
  }
  if (q.securityId !== undefined) p.security_id = q.securityId
  if (q.horizon !== undefined) p.horizon = q.horizon
  return p
}

/** A custom range needs both dates and the end may not come before the start. */
export function customRangeProblem(since: string, until: string): string | null {
  if (!since || !until) return 'Pick both dates.'
  if (until < since) return 'The end date is before the start date.'
  return null
}

export const NOT_RECORDED_NOTE =
  'A finished trade does not store the rule version it was made under, so the rule version reads "not recorded".'
