// Admin > Jobs: types and plain-English formatting for the scheduled-jobs table. Pure, so it can be tested.
// Every time is shown in India time (IST), whatever the viewer's own clock is set to.

export type JobRow = {
  id: string
  name: string
  about: string
  registered: boolean
  schedule: string | null
  next_run: string | null
  last_started_at: string | null
  last_finished_at: string | null
  last_duration_s: number | null
  last_status: 'ok' | 'failed' | null
  last_error_kind: string | null
  running_since: string | null
  last_missed_at: string | null
  last_skipped_at: string | null
}

export type AdminJobs = {
  generated_at: string
  worker_alive: boolean
  runs_available: boolean
  jobs: JobRow[]
}

/** One stock still missing the session's price, with the reason and the next step in plain English. */
export type IngestMissing = {
  symbol: string
  reason: string
  reason_text: string
  next_step: string
}

/** GET /admin/jobs/ingest: the last price-download report (#357). `available: false` = nothing recorded yet. */
export type IngestStatus = {
  available: boolean
  target_session: string | null
  last_run_at: string | null
  trigger: string | null
  attempts: number | null
  eligible_count: number | null
  fetched: number | null
  current: number | null
  missing_count: number
  missing: IngestMissing[]
  last_full_success_at: string | null
  alert_sent_at: string | null
  all_in: boolean
  /** The session the app expects now; `is_current` is false for an older day's record. */
  current_session: string
  is_current: boolean
}

export type IngestReason = { reason: string; reason_text: string; next_step: string; count: number }

/** One entry per distinct reason, in first-seen order, so each next step is shown once. */
export function nextSteps(missing: IngestMissing[]): IngestReason[] {
  const out = new Map<string, IngestReason>()
  for (const m of missing) {
    const seen = out.get(m.reason)
    if (seen) seen.count += 1
    else out.set(m.reason, { reason: m.reason, reason_text: m.reason_text, next_step: m.next_step, count: 1 })
  }
  return [...out.values()]
}

/** The price card's one-line answer. */
export function ingestHeadline(s: IngestStatus): string {
  if (!s.available) return 'No price download recorded yet.'
  const n = s.eligible_count ?? 0
  if (s.all_in) return `All ${n} stocks have today's price (checked ${formatIST(s.last_run_at)})`
  return `${s.missing_count} of ${n} stocks are missing today's price`
}

export type Tone = 'green' | 'amber' | 'red' | 'blue' | 'violet'

const IST_FORMAT = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata',
  day: '2-digit',
  month: 'short',
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
})

/** "2026-10-19T10:10:00Z" -> "19 Oct, 15:40" (IST). Empty or bad input -> "—". */
export function formatIST(iso: string | null | undefined): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return '—'
  const parts = Object.fromEntries(IST_FORMAT.formatToParts(d).map((p) => [p.type, p.value]))
  return `${parts.day} ${parts.month}, ${parts.hour === '24' ? '00' : parts.hour}:${parts.minute}`
}

/** Seconds -> "under 1 s", "4.2 s", "3 min 12 s", "1 h 5 min". */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null || Number.isNaN(seconds)) return '—'
  if (seconds < 1) return 'under 1 s'
  if (seconds < 60) return `${seconds < 10 ? seconds.toFixed(1) : Math.round(seconds)} s`
  const total = Math.round(seconds)
  if (total < 3600) {
    const m = Math.floor(total / 60)
    const s = total % 60
    return s ? `${m} min ${s} s` : `${m} min`
  }
  const h = Math.floor(total / 3600)
  const m = Math.floor((total % 3600) / 60)
  return m ? `${h} h ${m} min` : `${h} h`
}

// Error kinds (Python class names) that have a plainer name. Anything else is shown as it is.
const ERROR_WORDS: Record<string, string> = {
  OperationalError: 'database problem',
  TimeoutError: 'timed out',
  ReadTimeout: 'timed out',
  ConnectTimeout: 'timed out',
  ConnectionError: 'could not connect',
  TokenException: 'Zerodha login expired',
  NetworkException: 'Zerodha not reachable',
  RunBusyError: 'another brain run was busy',
  HTTPError: 'a website refused',
}

export function errorWords(kind: string | null | undefined): string {
  if (!kind) return 'unknown error'
  return ERROR_WORDS[kind] ?? kind
}

const ms = (iso: string | null | undefined) => (iso ? new Date(iso).getTime() : Number.NaN)

/** What the last run means, as a short label and a colour. */
export function jobState(job: JobRow): { label: string; tone: Tone; detail?: string } {
  if (job.running_since) return { label: 'Running', tone: 'blue', detail: `since ${formatIST(job.running_since)}` }
  const started = ms(job.last_started_at)
  if (job.last_missed_at && !(ms(job.last_missed_at) <= started)) {
    return { label: 'Missed', tone: 'amber', detail: `was due ${formatIST(job.last_missed_at)}` }
  }
  if (job.last_skipped_at && !(ms(job.last_skipped_at) <= started)) {
    return { label: 'Skipped', tone: 'amber', detail: 'the previous run was still going' }
  }
  if (job.last_status === 'failed') return { label: 'Failed', tone: 'red', detail: errorWords(job.last_error_kind) }
  if (job.last_status === 'ok') return { label: 'OK', tone: 'green' }
  return { label: 'Not run yet', tone: 'violet', detail: 'no run recorded yet' }
}

/** "due now" when the snapshot's next run time has already passed (the list refreshes about once a minute). */
export function formatNext(iso: string | null | undefined, nowMs: number): string {
  if (!iso) return '—'
  return ms(iso) <= nowMs ? 'due now' : formatIST(iso)
}

export function countFailed(jobs: JobRow[]): number {
  return jobs.filter((j) => jobState(j).label === 'Failed').length
}

// ------------------------------------------------------------------ the 15:45 scheduled scan --

export type ScanTrigger = 'scheduled' | 'retry' | 'recovery' | 'manual'

/** The 15:45 job's last run, from the run records. The two flags compare its date with the trading day. */
export type ScanScheduledRun = {
  last_started_at: string | null
  last_finished_at: string | null
  last_status: string | null
  last_error_kind: string | null
  last_missed_at: string | null
  running_since: string | null
  ran_for_session: boolean
  missed_for_session: boolean
}

/** The last scan result the bot recorded. A field the record does not carry is null, never a guessed zero. */
export type ScanResult = {
  target_session: string | null
  is_current: boolean
  trigger: ScanTrigger | null
  status: string | null
  recorded_at: string | null
  attempts: number | null
  prices_ready: boolean | null
  required_count: number | null
  arrived_count: number | null
  missing_count: number | null
  stocks_checked: number | null
  signals_generated: number | null
  skipped_stale_count: number | null
  error_count: number | null
  reason: string | null
}

/** The run that wrote the latest result when it was not the 15:45 one (a retry, the start-up check or by hand). */
export type ScanLatestRun = {
  trigger: ScanTrigger
  job_id: string | null
  last_started_at: string | null
  last_status: string | null
  last_error_kind: string | null
}

/** GET /admin/jobs/scan (owner, read only). */
export type ScanStatus = {
  current_session: string
  runs_available: boolean
  scheduled: ScanScheduledRun
  latest: ScanResult | null
  latest_run: ScanLatestRun | null
}

type Label = { label: string; tone: Tone; detail?: string }

const SCAN_STATES: Record<string, Label> = {
  complete: { label: 'Done', tone: 'green' },
  partial: { label: 'Partly done', tone: 'amber', detail: "some stocks did not have the day's price" },
  waiting: { label: 'Waiting for prices', tone: 'amber' },
  running: { label: 'Running', tone: 'blue' },
  gave_up: { label: 'Did not run', tone: 'red' },
  interrupted: { label: 'Stopped part-way', tone: 'red', detail: 'it was not re-run, so nothing is doubled' },
  not_started: { label: 'Not started', tone: 'violet' },
}

/** What the recorded scan status means, as a short label and a colour. */
export function scanState(status: string | null | undefined): Label {
  return (status && SCAN_STATES[status]) || { label: 'Unknown', tone: 'violet' }
}

const TRIGGER_WORDS: Record<ScanTrigger, string> = {
  scheduled: 'the 15:45 scheduled run',
  retry: 'a retry (waiting for late prices)',
  recovery: 'the start-up check (the worker was down at 15:45)',
  manual: 'a scan started by hand',
}

export function triggerWords(trigger: ScanTrigger | null | undefined): string {
  return trigger ? TRIGGER_WORDS[trigger] : 'an unknown run'
}

/** Did the 15:45 run happen for this trading day, and how did it end. */
export function scheduledState(s: ScanStatus): Label {
  const run = s.scheduled
  if (!s.runs_available) return { label: 'Unknown', tone: 'amber', detail: 'the run records could not be read' }
  if (run.running_since) return { label: 'Running', tone: 'blue', detail: `since ${formatIST(run.running_since)}` }
  if (run.ran_for_session) {
    if (run.last_status === 'failed') {
      return { label: 'Failed', tone: 'red', detail: errorWords(run.last_error_kind) }
    }
    return { label: 'Ran', tone: 'green', detail: `started ${formatIST(run.last_started_at)}` }
  }
  if (run.missed_for_session) {
    return { label: 'Missed', tone: 'amber', detail: `was due ${formatIST(run.last_missed_at)}; it did not start` }
  }
  return {
    label: 'Not run yet',
    tone: 'violet',
    detail: run.last_started_at ? `last ran ${formatIST(run.last_started_at)}` : 'no run recorded yet',
  }
}
