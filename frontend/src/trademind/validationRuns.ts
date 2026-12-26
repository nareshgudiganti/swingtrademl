// The owner's read-only list of past validation runs (V2-M05-T05): the shape of /brain/observatory/validation-runs and
// its plain-English words. Text only: nothing here runs, writes or judges anything.

export interface RunFact {
  id: string
  label: string
  value: string | null
  source: string | null
  problem: boolean
}

export interface RunItem {
  text: string
  source: string
  problem: boolean
}

export interface ValidationRun {
  id: string
  title: string
  report: string
  state: 'ok' | 'not_recorded' | 'withheld'
  note: string
  period_from: string | null
  period_to: string | null
  period_label: string
  reviewed_verdict: boolean
  lineage: RunFact[]
  missing: RunItem[]
  errors: RunItem[]
  limitations: RunItem[]
  checks: RunItem[]
}

export interface ValidationRuns {
  runs: ValidationRun[]
  counts: { runs: number; unreadable: number; withheld: number; commit_not_found: number; limits_not_found: number; quote_problems: number }
  limits: string[]
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`

/** The page's answer, first: how many runs are on record and what this screen did not find. */
export function headline(c: ValidationRuns['counts']): string {
  if (c.runs === 0) return 'No past test runs are recorded.'
  return `${plural(c.runs, 'past test run is', 'past test runs are')} on record.`
}

export function gapText(c: ValidationRuns['counts']): string {
  const out: string[] = []
  if (c.quote_problems > 0) out.push(`${plural(c.quote_problems, 'checked quote is', 'checked quotes are')} no longer in the report. Read the report itself.`)
  if (c.commit_not_found > 0) out.push(`For ${plural(c.commit_not_found, 'run', 'runs')}, this screen found no code version.`)
  if (c.limits_not_found > 0) out.push(`For ${plural(c.limits_not_found, 'run', 'runs')}, it found no limits.`)
  if (c.commit_not_found > 0 || c.limits_not_found > 0) out.push('The report may still say.')
  if (c.unreadable > 0) out.push(`${plural(c.unreadable, 'report', 'reports')} could not be read on this server.`)
  if (c.withheld > 0) out.push(`${plural(c.withheld, 'run is', 'runs are')} hidden while the blind trial is sealed.`)
  return out.join(' ')
}

export const NOT_FOUND = 'Not found by this screen. See the report.'
export const NOTHING_FOUND = 'Nothing found by this screen. See the report.'

export function periodText(r: ValidationRun): string {
  if (r.state === 'withheld') return 'Hidden'
  const label = r.period_label === 'Days tested' ? '' : `${r.period_label} `
  if (r.period_from && r.period_to) return `${label}${r.period_from} to ${r.period_to}`
  return r.lineage.some((f) => f.id === 'period' && f.value) ? 'Days tested: open to see' : 'Days tested not found by this screen'
}
