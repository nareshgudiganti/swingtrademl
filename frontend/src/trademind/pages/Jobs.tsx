// Admin > Jobs: every scheduled job, when it last ran, how long it took, whether it worked, and when it runs
// next. Owner only, read only — nothing here can start or change a job. Times are India time (IST).

import { useQuery } from '@tanstack/react-query'

import { api } from '../../api/client'
import {
  countFailed,
  errorWords,
  formatDuration,
  formatIST,
  formatNext,
  ingestHeadline,
  jobState,
  nextSteps,
  scanState,
  scheduledState,
  triggerWords,
  type IngestStatus,
  type ScanStatus,
} from '../jobs'
import { Card, PageHead, Tag } from '../ui'

const upperFirst = (t: string) => t.charAt(0).toUpperCase() + t.slice(1)

/** "Today's prices": did every stock get the session's price, and if not, which ones, why, and what to do. */
export function IngestCard({ data }: { data: IngestStatus }) {
  const headline = ingestHeadline(data)
  if (!data.available) {
    return (
      <Card title="Today's prices">
        <p className="tm-dim" style={{ margin: 0 }} data-testid="ingest-headline">
          {headline}
        </p>
      </Card>
    )
  }
  const steps = nextSteps(data.missing)
  if (!data.is_current) {
    // An older day's record: never present it as today's.
    return (
      <Card title="Today's prices" sub={`Trading day ${data.current_session}`}>
        <p style={{ margin: 0 }} data-testid="ingest-headline">
          <Tag tone="amber">Not yet</Tag> No price download recorded yet for this trading day. The last one was for{' '}
          {data.target_session}.
        </p>
      </Card>
    )
  }
  return (
    <Card title="Today's prices" sub={data.target_session ? `Trading day ${data.target_session}` : undefined}>
      <p style={{ marginTop: 0 }} data-testid="ingest-headline">
        <Tag tone={data.all_in ? 'green' : 'red'}>{data.all_in ? 'All in' : 'Missing'}</Tag> {headline}
      </p>
      {!data.all_in && (
        <>
          <div className="tm-table-wrap" tabIndex={0} role="region" aria-label="Table, scroll sideways to see more">
            <table className="tm-table" data-testid="ingest-missing">
              <thead>
                <tr>
                  <th>Stock</th>
                  <th>Why</th>
                </tr>
              </thead>
              <tbody>
                {data.missing.map((m) => (
                  <tr key={m.symbol} data-symbol={m.symbol}>
                    <td className="tm-strong">{m.symbol}</td>
                    <td className="tm-wrap">{upperFirst(m.reason_text)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div data-testid="ingest-next-steps">
            <p className="tm-strong" style={{ marginBottom: 4 }}>
              What to do
            </p>
            <ul style={{ marginTop: 0 }}>
              {steps.map((s) => (
                <li key={s.reason} data-reason={s.reason}>
                  {upperFirst(s.reason_text)} ({s.count} {s.count === 1 ? 'stock' : 'stocks'}): {s.next_step}
                </li>
              ))}
            </ul>
          </div>
          <p className="tm-dim" style={{ marginBottom: 0 }}>
            Last time every price was in: {formatIST(data.last_full_success_at)}.{' '}
            {data.alert_sent_at ? `Alert sent ${formatIST(data.alert_sent_at)}.` : 'No alert sent yet.'}{' '}
            Last checked {formatIST(data.last_run_at)}.
          </p>
        </>
      )}
    </Card>
  )
}

const n = (v: number | null) => (v == null ? '—' : String(v))

/** "15:45 scheduled scan": did the 15:45 run happen for this trading day, on that day's prices, how many stocks
 * it checked or skipped as stale, and why it waited or failed. A retry, the start-up check or a scan started by
 * hand that wrote the latest result is named on its own line, apart from the 15:45 run. */
export function ScanCard({ data }: { data: ScanStatus }) {
  const sched = scheduledState(data)
  const latest = data.latest
  return (
    <Card title="15:45 scheduled scan" sub={`Trading day ${data.current_session}`}>
      <p style={{ marginTop: 0 }} data-testid="scan-scheduled">
        <span className="tm-strong">15:45 run: </span>
        <Tag tone={sched.tone}>{sched.label}</Tag> {sched.detail}
      </p>
      {!latest ? (
        <p className="tm-dim" style={{ marginBottom: 0 }} data-testid="scan-latest">
          No scan result recorded yet.
        </p>
      ) : !latest.is_current ? (
        // An older day's result: never present it as today's.
        <p style={{ marginBottom: 0 }} data-testid="scan-latest">
          <Tag tone="amber">Not yet</Tag> No scan result yet for this trading day. The last one was for{' '}
          {latest.target_session ?? 'an unknown day'}.
        </p>
      ) : (
        <div data-testid="scan-latest">
          <p style={{ marginBottom: 4 }}>
            <span className="tm-strong">Latest result: </span>
            <Tag tone={scanState(latest.status).tone}>{scanState(latest.status).label}</Tag>{' '}
            {scanState(latest.status).detail}
          </p>
          {data.latest_run ? (
            <p className="tm-dim" style={{ marginTop: 0 }} data-testid="scan-latest-run">
              The latest result came from {triggerWords(data.latest_run.trigger)}
              {data.latest_run.last_started_at ? `, started ${formatIST(data.latest_run.last_started_at)}` : ''}
              {data.latest_run.last_status === 'failed'
                ? ` (that run failed: ${errorWords(data.latest_run.last_error_kind)})`
                : ''}
              , not from the 15:45 run.
            </p>
          ) : (
            <p className="tm-dim" style={{ marginTop: 0 }}>
              From {triggerWords(latest.trigger)}. Recorded {formatIST(latest.recorded_at)}.
            </p>
          )}
          <ul style={{ marginTop: 0, marginBottom: 0 }}>
            <li>
              Prices: {n(latest.arrived_count)} of {n(latest.required_count)} stocks had the day's price
              {latest.missing_count ? ` (${latest.missing_count} missing)` : ''}
            </li>
            <li>Stocks checked: {n(latest.stocks_checked)}</li>
            <li>Skipped, price too old: {n(latest.skipped_stale_count)}</li>
            <li>New signals: {n(latest.signals_generated)}</li>
            <li>Errors: {n(latest.error_count)}</li>
            {latest.reason && <li>Why: {latest.reason}</li>}
          </ul>
          <p className="tm-dim" style={{ marginBottom: 0 }}>
            "Stocks checked" counts every stock the strategies looked at, the skipped ones included. Error details are
            in the worker log and the Telegram alert.
          </p>
        </div>
      )}
    </Card>
  )
}

export default function Jobs() {
  const q = useQuery({ queryKey: ['admin-jobs'], queryFn: api.adminJobs, refetchInterval: 30_000 })
  const ingest = useQuery({ queryKey: ['admin-jobs-ingest'], queryFn: api.adminIngest, refetchInterval: 30_000 })
  const scan = useQuery({ queryKey: ['admin-jobs-scan'], queryFn: api.adminScan, refetchInterval: 30_000 })
  const data = q.data
  const now = data ? Date.parse(data.generated_at) : Date.now()
  const failed = data ? countFailed(data.jobs) : 0

  return (
    <div className="tm-page tm-grid">
      <PageHead
        title="Jobs"
        sub="Everything the bot does on a timer. All times are India time (IST). Refreshes every 30 seconds."
      />

      {q.isLoading && <p className="tm-dim">Loading…</p>}
      {q.isError && <p className="tm-neg">Could not load the job list. Try again shortly.</p>}

      {ingest.data && <IngestCard data={ingest.data} />}
      {ingest.isError && <p className="tm-neg">Could not load today's price check. Try again shortly.</p>}

      {scan.data && <ScanCard data={scan.data} />}
      {scan.isError && <p className="tm-neg">Could not load the 15:45 scan summary. Try again shortly.</p>}

      {data && (
        <>
          {!data.worker_alive && (
            <Card glow title="The background worker is not answering">
              <p className="tm-neg" style={{ margin: 0 }}>
                No heartbeat for over 3 minutes. Jobs are probably not running; the list below is the last one the
                worker sent.
              </p>
            </Card>
          )}
          {!data.runs_available && (
            <p className="tm-neg" data-testid="jobs-runs-missing">
              Could not read the last-run records (Redis did not answer). Schedules and next runs are still shown.
            </p>
          )}

          <Card
            title={`${data.jobs.length} scheduled jobs`}
            sub={failed ? `${failed} failed on their last run.` : 'None failed on their last run.'}
          >
            {data.jobs.length === 0 ? (
              <p className="tm-dim">The worker has not sent its job list yet.</p>
            ) : (
              <div className="tm-table-wrap" tabIndex={0} role="region" aria-label="Table, scroll sideways to see more">
                <table className="tm-table" data-testid="jobs-table">
                  <thead>
                    <tr>
                      <th>Job</th>
                      <th>Schedule</th>
                      <th>Last run started</th>
                      <th>Took</th>
                      <th>Result</th>
                      <th>Next run</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.jobs.map((j) => {
                      const st = jobState(j)
                      return (
                        <tr key={j.id} data-job={j.id}>
                          <td className="tm-wrap">
                            <div className="tm-strong">{j.name}</div>
                            {j.about && <div className="tm-dim">{j.about}</div>}
                          </td>
                          <td className="tm-wrap">{j.registered ? j.schedule ?? '—' : 'No longer scheduled'}</td>
                          <td>{formatIST(j.last_started_at)}</td>
                          <td>{formatDuration(j.last_duration_s)}</td>
                          <td className="tm-wrap">
                            <Tag tone={st.tone}>{st.label}</Tag>
                            {st.detail && <div className="tm-dim">{st.detail}</div>}
                          </td>
                          <td>{j.registered ? formatNext(j.next_run, now) : '—'}</td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            )}
            <p className="tm-dim" style={{ marginBottom: 0 }}>
              "Not run yet" means no run has been recorded since run tracking was added. "Failed" shows only the kind
              of error; the full message is in the worker log and the Telegram alert.
            </p>
          </Card>
        </>
      )}
    </div>
  )
}
