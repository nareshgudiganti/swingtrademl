// Admin > Jobs (/trademind/jobs, owner only), in a real browser on the New look: every scheduled job with its last
// run, how long it took, its result and its next run; today's price download; today's 15:45 scan. Every word comes
// from the four owner-only reads (GET /admin/jobs, /admin/jobs/ingest, /admin/jobs/scan, /admin/jobs/feed-revisions); the page judges nothing
// itself and writes nothing. Times are India time (IST). Fake backend only: nothing here starts or changes a job.
import type { Page } from '@playwright/test'

import type { AdminJobs, IngestStatus, JobRow, ScanSummary } from '../src/trademind/jobs'
import { mockApi, type Role } from './support/mockApi'
import { expect, openPage, test } from './support/test'

const json = (body: unknown, status = 200) => ({ status, contentType: 'application/json', body: JSON.stringify(body) })
const BACKUP_NOTE = 'Skipped: no backup folder is set (MODEL_BACKUP_DIR), so no model was copied.'

function job(id: string, o: Partial<JobRow> = {}): JobRow {
  return {
    id,
    name: `${id} (fictional job)`,
    about: `What ${id} does.`,
    registered: true,
    schedule: 'Every weekday at 15:40',
    next_run: '2026-12-23T10:10:00Z',
    last_started_at: '2026-12-22T10:10:00Z',
    last_finished_at: '2026-12-22T10:10:04Z',
    last_duration_s: 4.2,
    last_status: 'ok',
    last_error_kind: null,
    running_since: null,
    last_missed_at: null,
    last_skipped_at: null,
    last_note: null,
    on_time_state: 'on_time',
    on_time_text: null,
    expected_at: null,
    interrupted_text: null,
    ...o,
  }
}

/** One job in every state the table can show. Snapshot time 22 Dec 15:30 IST. */
const JOBS: AdminJobs = {
  generated_at: '2026-12-22T10:00:00Z',
  worker_alive: true,
  runs_available: true,
  jobs: [
    job('price_ingest'),
    job('backup_models', { last_duration_s: 0.3, last_note: BACKUP_NOTE }),
    job('brain_nightly', { last_status: 'failed', last_error_kind: 'OperationalError', last_duration_s: 192, on_time_state: 'failed' }),
    job('daily_scan', { on_time_state: 'overdue', on_time_text: 'Expected at 15:45; no start recorded.' }),
    job('groww_sync', { running_since: '2026-12-22T09:58:00Z', on_time_state: 'running' }),
    job('health_ping', { last_missed_at: '2026-12-22T10:20:00Z' }),
    job('weekly_report', {
      last_status: null, last_started_at: null, last_finished_at: null, last_duration_s: null,
      on_time_state: 'never_ran', next_run: '2026-12-22T09:00:00Z',
    }),
    job('brain_replay', { interrupted_text: 'The nightly brain run was cut off part-way (the worker restarted).' }),
    job('old_cleanup', { registered: false, schedule: null, next_run: null, on_time_state: null }),
  ],
}

const INGEST_MISSING: IngestStatus = {
  available: true,
  target_session: '2026-12-22',
  last_run_at: '2026-12-22T10:11:00Z',
  trigger: 'scheduled',
  attempts: 1,
  eligible_count: 50,
  fetched: 47,
  current: 47,
  missing_count: 3,
  missing: [
    { symbol: 'INFY', reason: 'no_data', reason_text: 'no price came back from the data source', next_step: 'Wait for the 16:30 retry.' },
    { symbol: 'ITC', reason: 'no_data', reason_text: 'no price came back from the data source', next_step: 'Wait for the 16:30 retry.' },
    { symbol: 'LT', reason: 'halted', reason_text: 'trading in this stock was halted', next_step: 'Nothing to do; it is skipped today.' },
  ],
  last_full_success_at: '2026-12-19T10:12:00Z',
  alert_sent_at: null,
  all_in: false,
  current_session: '2026-12-22',
  is_current: true,
}

const SCAN_DONE: ScanSummary = {
  available: true,
  today: '2026-12-22',
  current_session: '2026-12-22',
  is_current: true,
  runs_available: true,
  scheduled: { ran_today: true, started_at: '2026-12-22T10:15:00Z', status: 'ok', error_kind: null },
  target_session: '2026-12-22',
  status: 'complete',
  produced_by: 'retry',
  attempts: 2,
  last_run_at: '2026-12-22T10:31:00Z',
  prices_ready: true,
  waiting_reason: null,
  required_count: 50,
  arrived_count: 50,
  instruments_evaluated: 48,
  skipped_stale_count: 2,
  skipped_stale: ['INFY', 'ITC'],
  errors: 0,
  signals_generated: 3,
}

// The latest evening run, with one feed that was not compared.
const REVISIONS = {
  runs_available: true,
  runs: [
    {
      job_id: 'daily_market_feeds',
      name: 'NSE evening files',
      finished_at: '2026-12-22T13:50:00Z',
      recorded: true,
      total: 2,
      summary: 'NSE sent a different value for 2 stored feed row(s); the first stored value was kept (nothing was changed).',
      feeds: [
        { key: 'delivery', label: 'Closing price and delivery file', count: null },
        { key: 'upcoming_events', label: 'Results dates and company actions', count: 2 },
      ],
    },
  ],
}

type Answers = { jobs?: AdminJobs | 'error'; ingest?: IngestStatus | 'error'; scan?: ScanSummary | 'error' }

/** The four Jobs reads, plus a log of every /admin request (reads and any write). */
async function setup(page: Page, role: Role = 'owner', a: Answers = {}) {
  await mockApi(page, { role })
  const seen: string[] = []
  const answer = (body: unknown) => (body === 'error' ? json({ detail: 'boom' }, 500) : json(body))
  await page.route(
    (u) => u.pathname.startsWith('/api/v1/admin/jobs'),
    (r) => {
      const path = new URL(r.request().url()).pathname
      seen.push(`${r.request().method()} ${path}`)
      if (r.request().method() !== 'GET') return r.fulfill(json({ detail: 'read only' }, 405))
      if (path === '/api/v1/admin/jobs') return r.fulfill(answer(a.jobs ?? JOBS))
      if (path === '/api/v1/admin/jobs/ingest') return r.fulfill(answer(a.ingest ?? INGEST_MISSING))
      if (path === '/api/v1/admin/jobs/scan') return r.fulfill(answer(a.scan ?? SCAN_DONE))
      if (path === '/api/v1/admin/jobs/feed-revisions') return r.fulfill(json(REVISIONS))
      return r.fulfill(json({ detail: 'Not Found' }, 404))
    },
  )
  return seen
}

async function openJobs(page: Page) {
  await openPage(page, '/trademind/jobs')
  await expect(page.getByRole('heading', { level: 1, name: 'Jobs' })).toBeVisible()
}

const row = (page: Page, id: string) => page.locator(`tr[data-job="${id}"]`)
const cells = (page: Page, id: string) => row(page, id).locator('td')

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('tm-look', 'new'))
})

test.describe('Admin > Jobs', () => {
  test('owner: every job state in plain words, with IST times, durations and next runs; the page only reads', async ({ page }) => {
    const seen = await setup(page)
    await openJobs(page)

    await expect(page.getByText('9 scheduled jobs')).toBeVisible()
    // The card line: failures, skipped work, late starts. Never "all started" while one is late.
    await expect(
      page.getByText('1 failed on its last run. 1 ran but skipped its work. 1 did not start when expected. 1 has no run recorded although one was due.'),
    ).toBeVisible()
    await expect(page.getByText('All started when expected.')).toHaveCount(0)

    // An OK run: start time and next run in IST, duration in plain words.
    await expect(cells(page, 'price_ingest')).toHaveText([
      'price_ingest (fictional job)What price_ingest does.', 'Every weekday at 15:40', '22 Dec, 15:40', '4.2 s', 'OK', '23 Dec, 15:40',
    ])
    // #1038: a backup that had no folder set is "Skipped" with its own sentence, never a plain OK.
    await expect(cells(page, 'backup_models').nth(4)).toHaveText(`Skipped${BACKUP_NOTE}`)
    await expect(cells(page, 'backup_models').nth(3)).toHaveText('under 1 s')
    await expect(cells(page, 'brain_nightly').nth(4)).toHaveText('Faileddatabase problem')
    await expect(cells(page, 'brain_nightly').nth(3)).toHaveText('3 min 12 s')
    await expect(cells(page, 'daily_scan').nth(4)).toHaveText('OverdueExpected at 15:45; no start recorded.')
    await expect(cells(page, 'groww_sync').nth(4)).toHaveText('Runningsince 22 Dec, 15:28')
    await expect(cells(page, 'health_ping').nth(4)).toHaveText('Missedwas due 22 Dec, 15:50')
    await expect(cells(page, 'weekly_report')).toHaveText([
      'weekly_report (fictional job)What weekly_report does.', 'Every weekday at 15:40', '—', '—', 'Not run yetno run recorded yet', 'due now',
    ])
    await expect(cells(page, 'brain_replay').nth(4)).toHaveText('InterruptedThe nightly brain run was cut off part-way (the worker restarted).')
    await expect(cells(page, 'old_cleanup').nth(1)).toHaveText('No longer scheduled')
    await expect(cells(page, 'old_cleanup').nth(5)).toHaveText('—')

    const revisions = page.getByTestId('feed-revisions-daily_market_feeds')
    await expect(revisions).toContainText('last run finished 22 Dec, 19:20')
    await expect(revisions).toContainText('NSE sent a different value for 2 stored feed row(s)')
    await expect(revisions.locator('tbody tr')).toHaveText([
      'Closing price and delivery fileNot checked',
      'Results dates and company actions2',
    ])

    // Read only: four reads, no write, and no button that could start or change a job.
    expect(new Set(seen)).toEqual(new Set(['GET /api/v1/admin/jobs', 'GET /api/v1/admin/jobs/ingest', 'GET /api/v1/admin/jobs/scan', 'GET /api/v1/admin/jobs/feed-revisions']))
    await expect(page.locator('main, .tm-page').getByRole('button', { name: /run|start|retry|stop/i })).toHaveCount(0)
  })

  test("owner: today's prices list each missing stock with why, and what to do once per reason", async ({ page }) => {
    await setup(page)
    await openJobs(page)
    await expect(page.getByTestId('ingest-headline')).toHaveText("Missing 3 of 50 stocks are missing today's price")
    const missing = page.getByTestId('ingest-missing').locator('tbody tr')
    await expect(missing).toHaveText([
      'INFYNo price came back from the data source',
      'ITCNo price came back from the data source',
      'LTTrading in this stock was halted',
    ])
    await expect(page.getByTestId('ingest-next-steps').locator('li')).toHaveText([
      'No price came back from the data source (2 stocks): Wait for the 16:30 retry.',
      'Trading in this stock was halted (1 stock): Nothing to do; it is skipped today.',
    ])
    await expect(page.getByText('Last time every price was in: 19 Dec, 15:42. No alert sent yet. Last checked 22 Dec, 15:41.')).toBeVisible()
  })

  test("owner: today's scan says the 15:45 run happened and which run produced the result", async ({ page }) => {
    await setup(page)
    await openJobs(page)
    await expect(page.getByTestId('scan-scheduled')).toHaveText(
      'Scheduled 15:45 scan: ran at 15:45. The scan itself was carried out by a retry (2nd try).',
    )
    const final = page.getByTestId('scan-final')
    await expect(final).toContainText('Done')
    await expect(final).toContainText('Final result: done by a retry (2nd try) at 22 Dec, 16:01 using 22 Dec prices')
    await expect(final).toContainText('checked 48')
    await expect(final).toContainText('skipped 2 (old prices)')
    await expect(final).toContainText('0 errors')
    await expect(page.getByTestId('scan-skipped')).toHaveText('Skipped because their price was old: INFY, ITC.')
  })

  test('owner: a silent worker, unreadable run records, all prices in, and a scan only from an older day', async ({ page }) => {
    await setup(page, 'owner', {
      jobs: { ...JOBS, worker_alive: false, runs_available: false },
      ingest: { ...INGEST_MISSING, all_in: true, missing_count: 0, missing: [] },
      scan: {
        ...SCAN_DONE,
        is_current: false,
        runs_available: false,
        target_session: '2026-12-19',
        scheduled: { ran_today: false, started_at: null, status: null, error_kind: null },
      },
    })
    await openJobs(page)
    await expect(page.getByText('The background worker is not answering')).toBeVisible()
    await expect(page.getByText(/No heartbeat for over 3 minutes/)).toBeVisible()
    await expect(page.getByTestId('jobs-runs-missing')).toHaveText(
      'Could not read the last-run records (Redis did not answer). Schedules and next runs are still shown.',
    )
    await expect(page.getByTestId('ingest-headline')).toHaveText("All in All 50 stocks have today's price (checked 22 Dec, 15:41)")
    await expect(page.getByTestId('ingest-missing')).toHaveCount(0)
    await expect(page.getByTestId('scan-scheduled')).toHaveText('Scheduled 15:45 scan: unknown (the run records could not be read).')
    await expect(page.getByTestId('scan-final')).toHaveText('Not yet No scan recorded yet for 22 Dec. The last record is from 19 Dec.')
    await expect(page.getByTestId('scan-skipped')).toHaveCount(0) // an older day's skipped list is never shown as today's
  })

  test("owner: an older day's price record is never shown as today's, and a waiting scan says why", async ({ page }) => {
    await setup(page, 'owner', {
      ingest: { ...INGEST_MISSING, is_current: false, target_session: '2026-12-19' },
      scan: { ...SCAN_DONE, status: 'waiting', produced_by: 'scheduled', attempts: 1, last_run_at: '2026-12-22T10:15:00Z', waiting_reason: '12 of 50 prices arrived', skipped_stale: [], skipped_stale_count: null },
    })
    await openJobs(page)
    await expect(page.getByTestId('ingest-headline')).toHaveText(
      'Not yet No price download recorded yet for this trading day. The last one was for 2026-12-19.',
    )
    await expect(page.getByTestId('ingest-missing')).toHaveCount(0)
    await expect(page.getByTestId('scan-scheduled')).toHaveText('Scheduled 15:45 scan: ran at 15:45, waited: prices not ready.')
    await expect(page.getByTestId('scan-final')).toHaveText(
      'Waiting Not done yet: waiting for prices (12 of 50 prices arrived). Last tried by the scheduled 15:45 run at 22 Dec, 15:45.',
    )
  })

  test('owner: when the reads fail, each part says so in plain words and the page still stands', async ({ page }) => {
    await setup(page, 'owner', { jobs: 'error', ingest: 'error', scan: 'error' })
    await openJobs(page)
    await expect(page.getByText('Could not load the job list. Try again shortly.')).toBeVisible({ timeout: 15_000 })
    await expect(page.getByText("Could not load today's price check. Try again shortly.")).toBeVisible()
    await expect(page.getByText("Could not load today's scan summary. Try again shortly.")).toBeVisible()
    await expect(page.getByTestId('jobs-table')).toHaveCount(0)
  })

  test('at 375 px the page does not scroll sideways; the job table scrolls inside its card', async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 800 })
    await setup(page)
    await openJobs(page)
    await expect(row(page, 'price_ingest')).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    expect(await page.getByTestId('jobs-table').locator('xpath=..').evaluate((el) => getComputedStyle(el).overflowX)).toMatch(/auto|scroll/)
  })

  test('member: Jobs is owner only; it goes to Today and reads nothing from it', async ({ page }) => {
    const seen = await setup(page, 'member')
    await openPage(page, '/trademind/jobs')
    await expect(page).toHaveURL(/\/trademind$/)
    await expect(page.getByRole('heading', { level: 1, name: 'Jobs' })).toHaveCount(0)
    expect(seen).toEqual([])
  })
})
