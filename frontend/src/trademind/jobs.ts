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
  /** #404: a fixed sentence the job left when it finished without doing its work (e.g. backup folder not set). */
  last_note?: string | null
  /** V2-M08-T03: did the job start when its schedule said it should? Judged by the server, never guessed here. */
  on_time_state?: OnTimeState | null
  on_time_text?: string | null
  expected_at?: string | null
  /** V2-M08-T07 G1: set by the server when the scheduled nightly brain run was cut off (plain sentence). */
  interrupted_text?: string | null
}

export type OnTimeState = 'on_time' | 'running' | 'failed' | 'overdue' | 'never_ran' | 'not_due' | 'unknown'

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

/** GET /admin/jobs/feed-revisions: rows NSE sent a different value for, on each files job's latest run only.
 *  `count: null` = that feed was not compared in that run; it is never the same as zero. */
export type FeedRevisionRun = {
  job_id: string
  name: string
  finished_at: string | null
  recorded: boolean
  total: number | null
  summary: string | null
  feeds: { key: string; label: string; count: number | null }[]
}

export type FeedRevisions = {
  runs_available: boolean
  runs: FeedRevisionRun[]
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

/** "2026-10-19T10:10:00Z" -> "19 Oct, 15:40" (IST). Empty or bad input -> "â€”". */
export function formatIST(iso: string | null | undefined): string {
  if (!iso) return 'â€”'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return 'â€”'
  const parts = Object.fromEntries(IST_FORMAT.formatToParts(d).map((p) => [p.type, p.value]))
  return `${parts.day} ${parts.month}, ${parts.hour === '24' ? '00' : parts.hour}:${parts.minute}`
}

/** Seconds -> "under 1 s", "4.2 s", "3 min 12 s", "1 h 5 min". */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null || Number.isNaN(seconds)) return 'â€”'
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
  // Interrupted first: the server decides it from the brain-run lock, so a leftover 'running since' left by a
  // restarted worker must not hide it.
  if (job.interrupted_text) return { label: 'Interrupted', tone: 'red', detail: job.interrupted_text }
  if (job.running_since) return { label: 'Running', tone: 'blue', detail: `since ${formatIST(job.running_since)}` }
  if (job.on_time_state === 'overdue') return { label: 'Overdue', tone: 'red', detail: job.on_time_text ?? undefined }
  const started = ms(job.last_started_at)
  if (job.last_missed_at && !(ms(job.last_missed_at) <= started)) {
    return { label: 'Missed', tone: 'amber', detail: `was due ${formatIST(job.last_missed_at)}` }
  }
  if (job.last_skipped_at && !(ms(job.last_skipped_at) <= started)) {
    return { label: 'Skipped', tone: 'amber', detail: 'the previous run was still going' }
  }
  if (job.last_status === 'failed') return { label: 'Failed', tone: 'red', detail: errorWords(job.last_error_kind) }
  if (job.last_status === 'ok' && job.last_note) return { label: 'Skipped', tone: 'amber', detail: job.last_note }
  if (job.last_status === 'ok') return { label: 'OK', tone: 'green' }
  return { label: 'Not run yet', tone: 'violet', detail: 'no run recorded yet' }
}

/** "due now" when the snapshot's next run time has already passed (the list refreshes about once a minute). */
export function formatNext(iso: string | null | undefined, nowMs: number): string {
  if (!iso) return 'â€”'
  return ms(iso) <= nowMs ? 'due now' : formatIST(iso)
}

export function countFailed(jobs: JobRow[]): number {
  // An overdue job whose last run also failed is both: the row shows Overdue, the count still includes it.
  return jobs.filter(
    (j) => jobState(j).label === 'Failed' || (j.on_time_state === 'overdue' && j.last_status === 'failed'),
  ).length
}

// States the server judged as answered: nothing missing. Anything else (overdue, never ran, unknown, or no
// state at all from an older server) is not "on time", so the card never claims it by default.
const ANSWERED = new Set<OnTimeState>(['on_time', 'running', 'failed', 'not_due'])

/** The job card's one line: failures on the last run, then scheduled jobs that did not start when expected. */
export function jobsSummary(failed: number, jobs: JobRow[]): string {
  const fail =
    failed === 0
      ? 'None failed on their last run.'
      : `${failed} failed on ${failed === 1 ? 'its' : 'their'} last run.`
  const scheduled = jobs.filter((j) => j.registered)
  const overdue = scheduled.filter((j) => j.on_time_state === 'overdue').length
  const neverRan = scheduled.filter((j) => j.on_time_state === 'never_ran').length
  const answered = scheduled.filter((j) => j.on_time_state && ANSWERED.has(j.on_time_state)).length
  const unchecked = scheduled.length - answered - overdue - neverRan
  const parts: string[] = []
  const skipped = scheduled.filter((j) => j.last_status === 'ok' && j.last_note).length
  if (skipped) parts.push(`${skipped} ran but skipped ${skipped === 1 ? 'its' : 'their'} work.`)
  if (overdue) parts.push(`${overdue} did not start when expected.`)
  if (neverRan) parts.push(`${neverRan} ${neverRan === 1 ? 'has' : 'have'} no run recorded although one was due.`)
  if (unchecked) parts.push(`${unchecked} could not be checked.`)
  const late = overdue + neverRan + unchecked
  // Nothing scheduled means nothing was checked: never say "all started" about zero jobs.
  const closing = scheduled.length === 0 ? ['No scheduled jobs to check.'] : late ? [] : ['All started when expected.']
  return [fail, ...parts, ...closing].join(' ')
}

// ---------------------------------------------------------------- Today's scan (R03) --

export type ScanTrigger = 'scheduled' | 'retry' | 'recovery' | 'manual'

/** GET /admin/jobs/scan: the daily scan, from the scan record (latest attempt) and the 15:45 job's own run. */
export type ScanSummary = {
  available: boolean
  today: string
  current_session: string
  /** False when the scan record is for an older trading day, not the one the app expects now. */
  is_current: boolean
  runs_available: boolean
  scheduled: { ran_today: boolean; started_at: string | null; status: 'ok' | 'failed' | null; error_kind: string | null }
  target_session: string | null
  status: 'not_started' | 'waiting' | 'running' | 'partial' | 'complete' | 'gave_up' | 'interrupted' | 'unknown' | null
  produced_by: ScanTrigger | null
  attempts: number | null
  last_run_at: string | null
  prices_ready: boolean | null
  waiting_reason: string | null
  required_count: number | null
  arrived_count: number | null
  instruments_evaluated: number | null
  skipped_stale_count: number | null
  skipped_stale: string[]
  /** A count only; the error text is never sent. */
  errors: number | null
  signals_generated: number | null
}

const ORDINALS = ['', '1st', '2nd', '3rd']
const ordinal = (n: number) => ORDINALS[n] ?? `${n}th`

const DAY_FORMAT = new Intl.DateTimeFormat('en-IN', { timeZone: 'UTC', day: '2-digit', month: 'short' })
/** "2026-12-12" -> "12 Dec". Anything else is returned as it is. */
export function formatDay(day: string | null | undefined): string {
  if (!day || !/^\d{4}-\d{2}-\d{2}$/.test(day)) return day ?? '—'
  return DAY_FORMAT.format(new Date(`${day}T00:00:00Z`))
}

/** "2026-12-14T16:20:00+05:30" -> "16:20" (IST). */
export function formatTimeIST(iso: string | null | undefined): string {
  const t = formatIST(iso)
  return t === '—' ? t : (t.split(', ')[1] ?? t)
}

/** Who produced the current result, in plain words. */
export function scanWho(s: ScanSummary): string {
  switch (s.produced_by) {
    case 'scheduled':
      return 'the scheduled 15:45 run'
    case 'retry':
      return s.attempts ? `a retry (${ordinal(s.attempts)} try)` : 'a retry'
    case 'recovery':
      return s.attempts && s.attempts > 1 ? `start-up recovery (${ordinal(s.attempts)} try)` : 'start-up recovery'
    case 'manual':
      return s.attempts && s.attempts > 1 ? `a manual run (${ordinal(s.attempts)} try)` : 'a manual run'
    default:
      return 'an unknown run'
  }
}

/** Line 1: did the scheduled 15:45 job run today, and what came of it. */
export function scanScheduledLine(s: ScanSummary): string {
  const label = 'Scheduled 15:45 scan:'
  const run = s.scheduled
  if (!run.ran_today) {
    return s.runs_available
      ? `${label} has not run today.`
      : `${label} unknown (the run records could not be read).`
  }
  const at = `ran at ${formatTimeIST(run.started_at)}`
  if (run.status === 'failed') return `${label} ${at} but failed (${errorWords(run.error_kind)}).`
  if (!s.available || !s.is_current) return `${label} ${at}. No result recorded for this trading day yet.`
  if (s.produced_by === 'scheduled') {
    if (s.status === 'waiting') return `${label} ${at}, waited: prices not ready.`
    if (s.status === 'gave_up') return `${label} ${at}, gave up.`
    if (s.status === 'interrupted') return `${label} ${at}, stopped part-way.`
    if (s.status === 'running') return `${label} ${at}, still running.`
    return `${label} ${at}, finished the scan.`
  }
  return `${label} ${at}. The scan itself was carried out by ${scanWho(s)}.`
}

/** Line 2: the result as it stands now, and who produced it. */
export function scanFinalLine(s: ScanSummary): string {
  if (!s.available) return 'No scan has been recorded yet.'
  if (!s.is_current) {
    return `No scan recorded yet for ${formatDay(s.current_session)}. The last record is from ${formatDay(s.target_session)}.`
  }
  const when = formatIST(s.last_run_at)
  const who = scanWho(s)
  switch (s.status) {
    case 'complete':
    case 'partial': {
      const parts = [`Final result: done by ${who} at ${when} using ${formatDay(s.target_session)} prices`]
      if (s.instruments_evaluated != null) parts.push(`checked ${s.instruments_evaluated}`)
      if (s.skipped_stale_count != null) parts.push(`skipped ${s.skipped_stale_count} (old prices)`)
      if (s.errors != null) parts.push(`${s.errors} ${s.errors === 1 ? 'error' : 'errors'}`)
      return parts.join(' · ')
    }
    case 'waiting':
      return `Not done yet: waiting for prices${s.waiting_reason ? ` (${s.waiting_reason})` : ''}. Last tried by ${who} at ${when}.`
    case 'gave_up':
      return `Gave up: no scan for ${formatDay(s.target_session)}${s.waiting_reason ? ` (${s.waiting_reason})` : ''}. Last tried by ${who} at ${when}.`
    case 'interrupted':
      return `Stopped part-way (${who}, ${when}). It was not re-run, so no signal is doubled.`
    case 'running':
      return `Running now (started by ${who} at ${when}).`
    case 'not_started':
      return 'The scan has not started for this trading day.'
    default:
      return `Last record: ${who} at ${when}.`
  }
}
