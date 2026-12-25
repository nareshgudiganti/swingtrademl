// The owner's read-only list of past validation runs (V2-M05-T05): the shape of /brain/observatory/validation-runs and
// its plain-English words. Text only: nothing here runs, writes or judges anything.

export interface RunFact {
  id: string
  label: string
  value: string | null
  source: string | null
}

export interface RunItem {
  text: string
  source: string
}

export interface ValidationRun {
  id: string
  title: string
  report: string
  state: 'ok' | 'not_recorded' | 'withheld'
  note: string
  period_from: string | null
  period_to: string | null
  reviewed_verdict: boolean
  lineage: RunFact[]
  missing: RunItem[]
  errors: RunItem[]
  limitations: RunItem[]
}

export interface ValidationRuns {
  runs: ValidationRun[]
  counts: { runs: number; unreadable: number; withheld: number; without_commit: number; without_limits: number }
  limits: string[]
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`

/** The page's answer, first: how many runs are on record and what is most often absent. */
export function headline(c: ValidationRuns['counts']): string {
  if (c.runs === 0) return 'No past test runs are recorded.'
  return `${plural(c.runs, 'past test run is', 'past test runs are')} on record.`
}

export function gapText(c: ValidationRuns['counts']): string {
  const out: string[] = []
  if (c.without_commit > 0) out.push(`${c.without_commit} ${c.without_commit === 1 ? 'does' : 'do'} not record which version of the code made ${c.without_commit === 1 ? 'it' : 'them'}.`)
  if (c.without_limits > 0) out.push(`${c.without_limits} ${c.without_limits === 1 ? 'records' : 'record'} no limits of ${c.without_limits === 1 ? 'its' : 'their'} own.`)
  if (c.unreadable > 0) out.push(`${plural(c.unreadable, 'report', 'reports')} could not be read on this server.`)
  if (c.withheld > 0) out.push(`${plural(c.withheld, 'run is', 'runs are')} hidden while the blind trial is sealed.`)
  return out.join(' ')
}

export function periodText(r: ValidationRun): string {
  if (r.state === 'withheld') return 'Hidden'
  return r.period_from && r.period_to ? `${r.period_from} to ${r.period_to}` : 'Days tested not recorded'
}
