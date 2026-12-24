// Admin > Jobs: every scheduled job, when it last ran, how long it took, whether it worked, and when it runs
// next. Owner only, read only — nothing here can start or change a job. Times are India time (IST).

import { useQuery } from '@tanstack/react-query'

import { api } from '../../api/client'
import {
  countFailed,
  formatDay,
  formatDuration,
  formatIST,
  formatNext,
  ingestHeadline,
  jobState,
  jobsSummary,
  nextSteps,
  scanFinalLine,
  scanScheduledLine,
  type FeedRevisions,
  type IngestStatus,
  type ScanSummary,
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

const SKIPPED_SHOWN = 10

/** "Today's scan": did the scheduled 15:45 scan run, and which run (scheduled, retry, manual) gave the result. */
export function ScanCard({ data }: { data: ScanSummary }) {
  const current = data.available && data.is_current
  const tone = !current
    ? 'amber'
    : data.status === 'complete'
      ? 'green'
      : data.status === 'partial' || data.status === 'waiting' || data.status === 'running' || data.status === 'not_started'
        ? 'amber'
        : 'red'
  const label = !current
    ? 'Not yet'
    : data.status === 'complete' || data.status === 'partial'
      ? 'Done'
      : data.status === 'waiting' || data.status === 'running' || data.status === 'not_started'
        ? 'Waiting'
        : 'Problem'
  const skipped = current ? data.skipped_stale : []
  const more = (data.skipped_stale_count ?? skipped.length) - Math.min(skipped.length, SKIPPED_SHOWN)
  return (
    <Card title="Today's scan" sub={`Trading day ${formatDay(data.current_session)}`}>
      <p style={{ marginTop: 0 }} data-testid="scan-scheduled">
        {scanScheduledLine(data)}
      </p>
      <p style={{ margin: 0 }} data-testid="scan-final">
        <Tag tone={tone}>{label}</Tag> {scanFinalLine(data)}
      </p>
      {skipped.length > 0 && (
        <p className="tm-dim" style={{ marginBottom: 0 }} data-testid="scan-skipped">
          Skipped because their price was old: {skipped.slice(0, SKIPPED_SHOWN).join(', ')}
          {more > 0 ? ` and ${more} more` : ''}.
        </p>
      )}
    </Card>
  )
}

/** NSE files: rows NSE later sent a different value for. Detect only; the first stored value is kept. */
export function FeedRevisionsCard({ data }: { data: FeedRevisions }) {
  return (
    <Card title="NSE files: changed values" sub="The first value saved is always kept. Nothing is changed.">
      {!data.runs_available ? (
        <p className="tm-neg" style={{ margin: 0 }}>
          Could not read the last-run records (Redis did not answer), so the counts are unknown.
        </p>
      ) : (
        data.runs.map((r) => (
          <div key={r.job_id} data-testid={`feed-revisions-${r.job_id}`}>
            <p style={{ marginBottom: 4 }}>
              <span className="tm-strong">{r.name}</span>
              {r.finished_at && <span className="tm-dim"> (last run finished {formatIST(r.finished_at)})</span>}
            </p>
            {!r.recorded ? (
              <p className="tm-dim" style={{ marginTop: 0 }}>
                Not recorded: there is no count for this job's latest run.
              </p>
            ) : (
              <>
                <p style={{ marginTop: 0 }}>
                  {r.summary ??
                    (r.total === 0
                      ? 'No different values in the rows compared.'
                      : 'Nothing could be compared in this run.')}
                </p>
                <div className="tm-table-wrap" tabIndex={0} role="region" aria-label="Table, scroll sideways to see more">
                  <table className="tm-table">
                    <thead>
                      <tr>
                        <th>NSE information</th>
                        <th>Rows with a different value</th>
                      </tr>
                    </thead>
                    <tbody>
                      {r.feeds.map((f) => (
                        <tr key={f.key} data-feed={f.key}>
                          <td className="tm-wrap">{f.label}</td>
                          <td>{f.count ?? 'Not checked'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </div>
        ))
      )}
      <p className="tm-dim" style={{ marginBottom: 0 }}>
        Only the latest run of each job is shown. Older counts are not kept. "Not checked" means there was no saved
        row to compare with, or the check did not work; it does not mean nothing changed. A daily delivery file is
        usually downloaded only once, so a later change to it is not seen. Bulk and block deals cannot be checked.
      </p>
    </Card>
  )
}

export default function Jobs() {
  const q = useQuery({ queryKey: ['admin-jobs'], queryFn: api.adminJobs, refetchInterval: 30_000 })
  const ingest = useQuery({ queryKey: ['admin-jobs-ingest'], queryFn: api.adminIngest, refetchInterval: 30_000 })
  const scan = useQuery({ queryKey: ['admin-jobs-scan'], queryFn: api.adminScanSummary, refetchInterval: 30_000 })
  const revisions = useQuery({
    queryKey: ['admin-jobs-feed-revisions'],
    queryFn: api.adminFeedRevisions,
    refetchInterval: 30_000,
  })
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
      {scan.isError && <p className="tm-neg">Could not load today's scan summary. Try again shortly.</p>}

      {revisions.data && <FeedRevisionsCard data={revisions.data} />}
      {revisions.isError && <p className="tm-neg">Could not load the NSE changed-value counts. Try again shortly.</p>}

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
            sub={jobsSummary(failed, data.jobs)}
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
