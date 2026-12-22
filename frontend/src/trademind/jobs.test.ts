import { describe, expect, it } from 'vitest'

import {
  countFailed,
  errorWords,
  formatDuration,
  formatIST,
  formatNext,
  jobState,
  jobsSummary,
  type JobRow,
} from './jobs'

const base: JobRow = {
  id: 'daily_ingest',
  name: 'Daily candles',
  about: '',
  registered: true,
  schedule: 'Weekdays at 15:40',
  next_run: null,
  last_started_at: null,
  last_finished_at: null,
  last_duration_s: null,
  last_status: null,
  last_error_kind: null,
  running_since: null,
  last_missed_at: null,
  last_skipped_at: null,
}

describe('formatIST', () => {
  it('shows India time whatever the input zone', () => {
    expect(formatIST('2026-10-19T10:10:00Z')).toBe('19 Oct, 15:40')
    expect(formatIST('2026-10-19T15:40:00+05:30')).toBe('19 Oct, 15:40')
    expect(formatIST('2026-10-19T18:30:00Z')).toBe('20 Oct, 00:00')
  })
  it('shows a dash for nothing or nonsense', () => {
    expect(formatIST(null)).toBe('—')
    expect(formatIST('not a date')).toBe('—')
  })
})

describe('formatDuration', () => {
  it.each([
    [null, '—'],
    [0.2, 'under 1 s'],
    [4.24, '4.2 s'],
    [42, '42 s'],
    [60, '1 min'],
    [192, '3 min 12 s'],
    [3900, '1 h 5 min'],
    [7200, '2 h'],
  ])('%s -> %s', (s, text) => {
    expect(formatDuration(s as number | null)).toBe(text)
  })
})

describe('jobState', () => {
  it('ok, failed, running, not run yet', () => {
    expect(jobState({ ...base, last_status: 'ok', last_started_at: '2026-10-19T10:10:00Z' }).label).toBe('OK')
    const failed = jobState({ ...base, last_status: 'failed', last_error_kind: 'OperationalError' })
    expect(failed).toMatchObject({ label: 'Failed', tone: 'red', detail: 'database problem' })
    expect(jobState({ ...base, running_since: '2026-10-19T10:10:00Z' }).label).toBe('Running')
    expect(jobState(base).label).toBe('Not run yet')
  })
  it('a miss after the last run shows Missed; an older miss does not', () => {
    const run = { ...base, last_status: 'ok' as const, last_started_at: '2026-10-19T10:10:00Z' }
    expect(jobState({ ...run, last_missed_at: '2026-10-20T10:10:00Z' }).label).toBe('Missed')
    expect(jobState({ ...run, last_missed_at: '2026-10-18T10:10:00Z' }).label).toBe('OK')
    expect(jobState({ ...base, last_missed_at: '2026-10-18T10:10:00Z' }).label).toBe('Missed')
  })
  it('a skipped run after the last run shows Skipped', () => {
    const run = { ...base, last_status: 'ok' as const, last_started_at: '2026-10-19T10:10:00Z' }
    expect(jobState({ ...run, last_skipped_at: '2026-10-19T10:11:00Z' }).label).toBe('Skipped')
  })
  it('counts failed jobs', () => {
    expect(countFailed([base, { ...base, last_status: 'failed' }, { ...base, last_status: 'ok' }])).toBe(1)
  })
  it('a job that did not start when expected shows Overdue with the server sentence (V2-M08-T03)', () => {
    const text = 'Overdue: expected at 16:30 on 17 Dec, no start since 16:30 on 16 Dec.'
    const job = {
      ...base,
      last_status: 'ok' as const,
      last_started_at: '2026-12-16T11:00:00Z',
      on_time_state: 'overdue' as const,
      on_time_text: text,
    }
    expect(jobState(job)).toEqual({ label: 'Overdue', tone: 'red', detail: text })
    // Running still wins: a job that is running now is not overdue.
    expect(jobState({ ...job, running_since: '2026-12-17T11:05:00Z' }).label).toBe('Running')
  })
  it('a cut-off nightly brain run shows as Interrupted with the server sentence (V2-M08-T07 G1)', () => {
    const text = 'The nightly brain run for Fri 13 Nov was interrupted: it was cut off before it finished, and it was not re-run.'
    const job = { ...base, id: 'brain_nightly', interrupted_text: text }
    expect(jobState(job)).toEqual({ label: 'Interrupted', tone: 'red', detail: text })
    // The server only sends the sentence when no run is live, so a leftover 'running since' must not hide it.
    expect(jobState({ ...job, running_since: '2026-12-17T11:05:00Z' }).label).toBe('Interrupted')
    // No sentence: a real running job still shows Running, and the old labels are unchanged.
    expect(jobState({ ...job, interrupted_text: null, running_since: '2026-12-17T11:05:00Z' }).label).toBe('Running')
    expect(jobState({ ...job, interrupted_text: null }).label).toBe('Not run yet')
  })
  it('other on-time states keep the existing labels', () => {
    const run = { ...base, last_status: 'ok' as const, last_started_at: '2026-12-17T11:00:00Z' }
    expect(jobState({ ...run, on_time_state: 'on_time', on_time_text: 'Started on time.' }).label).toBe('OK')
    expect(jobState({ ...base, on_time_state: 'unknown', on_time_text: 'Unknown.' }).label).toBe('Not run yet')
  })
  it('a run that finished but did nothing shows the server note, not OK (#404)', () => {
    const note = 'Skipped: no backup folder is set (MODEL_BACKUP_DIR), so no model was copied.'
    const run = { ...base, id: 'backup_models', last_status: 'ok' as const, last_started_at: '2026-12-18T11:00:00Z' }
    expect(jobState({ ...run, last_note: note })).toEqual({ label: 'Skipped', tone: 'amber', detail: note })
    // Failed wins over an old note; a later clean run (note cleared) is OK again.
    const failed = jobState({ ...run, last_status: 'failed', last_error_kind: 'OSError', last_note: null })
    expect(failed).toMatchObject({ label: 'Failed', detail: 'OSError' })
    expect(jobState({ ...run, last_note: null }).label).toBe('OK')
    expect(jobState(run).label).toBe('OK') // older server without the field
  })
  it('the job card counts runs that skipped their work', () => {
    const skipped: JobRow = {
      ...base,
      last_status: 'ok',
      last_started_at: '2026-12-18T11:00:00Z',
      last_note: 'Skipped: no folder.',
      on_time_state: 'on_time',
    }
    expect(jobsSummary(0, [skipped])).toBe(
      'None failed on their last run. 1 ran but skipped its work. All started when expected.',
    )
    expect(jobsSummary(0, [{ ...skipped, last_note: null }])).toBe(
      'None failed on their last run. All started when expected.',
    )
  })
  describe('jobsSummary: never "all on time" by default', () => {
    const row = (on_time_state: JobRow['on_time_state'], registered = true): JobRow => ({
      ...base,
      registered,
      on_time_state,
      on_time_text: 'x',
    })
    it('all clean only when every scheduled job was judged on time, running, failed or not due', () => {
      const jobs = [row('on_time'), row('running'), row('failed'), row('not_due')]
      expect(jobsSummary(0, jobs)).toBe('None failed on their last run. All started when expected.')
    })
    it('overdue jobs are counted', () => {
      expect(jobsSummary(1, [row('on_time'), row('overdue'), row('overdue')])).toBe(
        '1 failed on its last run. 2 did not start when expected.',
      )
    })
    it('a job with no run although one was due is not called on time', () => {
      expect(jobsSummary(0, [row('on_time'), row('never_ran')])).toBe(
        'None failed on their last run. 1 has no run recorded although one was due.',
      )
    })
    it('worker down or records unreadable: every row unknown, so nothing is claimed', () => {
      expect(jobsSummary(0, [row('unknown'), row('unknown')])).toBe(
        'None failed on their last run. 2 could not be checked.',
      )
    })
    it('a server without the new fields is not called on time', () => {
      expect(jobsSummary(3, [base, base])).toBe('3 failed on their last run. 2 could not be checked.')
    })
    it('a job that is overdue and also failed its last run is counted as failed too', () => {
      const both: JobRow = { ...row('overdue'), last_status: 'failed', last_started_at: '2026-12-16T11:00:00Z' }
      expect(countFailed([both, row('on_time')])).toBe(1)
      expect(jobsSummary(countFailed([both]), [both])).toBe(
        '1 failed on its last run. 1 did not start when expected.',
      )
    })
    it('an empty job list never says all started when expected', () => {
      expect(jobsSummary(0, [])).toBe('None failed on their last run. No scheduled jobs to check.')
      expect(jobsSummary(0, [row('unknown', false)])).toBe('None failed on their last run. No scheduled jobs to check.')
    })
    it('records for jobs no longer scheduled are left out', () => {
      expect(jobsSummary(0, [row('on_time'), row('unknown', false)])).toBe(
        'None failed on their last run. All started when expected.',
      )
    })
  })
})

describe('errorWords and formatNext', () => {
  it('names known error kinds plainly and keeps unknown ones', () => {
    expect(errorWords('TokenException')).toBe('Zerodha login expired')
    expect(errorWords('KeyError')).toBe('KeyError')
    expect(errorWords(null)).toBe('unknown error')
  })
  it('says "due now" once the next run time has passed', () => {
    const now = Date.parse('2026-10-19T10:15:00Z')
    expect(formatNext('2026-10-19T10:10:00Z', now)).toBe('due now')
    expect(formatNext('2026-10-19T10:20:00Z', now)).toBe('19 Oct, 15:50')
    expect(formatNext(null, now)).toBe('—')
  })
})
