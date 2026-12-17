import { useCallback, useEffect, useState } from 'react'

import { ErrorBox, Loading } from '../components/Loading'
import type { AdminCall } from './AdminModules'
import AdminScoringData from './AdminScoringData'

// Admin only, read only: which 5D and 15D models exist, which are approved, when they last ran and whether the
// Brain used them. This screen only displays; nothing here can change, activate or train a model.

export type BrainUsage = { state: 'used' | 'shadow_only' | 'unknown'; label: string; last_session: string | null }
export type ModelRow = {
  id: number
  name: string
  version: string
  algorithm: string
  horizon_days: number
  status: string
  approval: { live_approved: boolean; label: string; role: string; role_recorded: boolean; approved_at: string | null; approved_by: string }
  evidence: Record<string, string | number>
  last_scored_at: string
  last_shadow_lane_day: string | null
  brain_usage: BrainUsage
}
export type JobRow = {
  id: string
  about: string
  scheduled: boolean
  schedule: string | null
  next_run: string | null
  last_started_at: string | null
  last_status: string | null
}
// V2-M03-T03: the three weekly train/serve reports (parity, input drift, training vs serving), read from files.
export type EvidenceState = 'passing' | 'mismatch' | 'stale' | 'unavailable'
export type TrainServeReport = {
  key: string
  title: string
  state: EvidenceState
  report_day: string | null
  written_at: string | null
  written_at_source: 'report' | 'file' | null
  file: string | null
  summary: string
  models: { name: string; state: EvidenceState; note: string }[]
}
export type TrainServe = { stale_after_days: number; reports: TrainServeReport[] }
export type ModelOverview = {
  horizons: Record<string, ModelRow[]>
  jobs: { worker_alive: boolean; runs_available: boolean; rows: JobRow[] }
  /** Optional: an older server sends none, and that reads as "not available", never as passing. */
  train_serve?: TrainServe
  not_recorded: string[]
}

const when = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata' }) + ' IST' : 'unknown'

// Only these exact words are a pass. Anything else, including a word this page does not know, is "not available".
const STATE_LABEL: Record<EvidenceState, string> = {
  passing: 'Passing',
  mismatch: 'Mismatch or failed check',
  stale: 'Stale: not current',
  unavailable: 'Not available: no evidence',
}
const stateOf = (s: string): EvidenceState => (Object.hasOwn(STATE_LABEL, s) ? (s as EvidenceState) : 'unavailable')

export function TrainServeView({ data }: { data: TrainServe | undefined }) {
  return (
    <section>
      <h3>Train/serve checks</h3>
      {!data ? (
        <p role="alert">Not available: the server sent no train/serve evidence.</p>
      ) : (
        <>
          <p>
            From the weekly reports. A report older than {data.stale_after_days} days is stale. Missing evidence never
            counts as a pass. This only shows information; no model or trade changes.
          </p>
          {data.reports.map((r) => {
            const state = stateOf(r.state)
            return (
              <div className="card" key={r.key} data-state={state}>
                <strong>{r.title}</strong>: {STATE_LABEL[state]}
                <ul>
                  <li>
                    {r.report_day ? `Report for ${r.report_day}` : 'No report date'}
                    {r.written_at ? `, written ${when(r.written_at)}${r.written_at_source === 'file' ? ' (file time)' : ''}` : ''}
                    {r.file ? ` (${r.file})` : ''}
                  </li>
                  <li>{r.summary}</li>
                  {r.models.map((m, i) => (
                    <li key={`${i}-${m.name}`}>
                      {m.name}: {stateOf(m.state)} ({m.note})
                      {state === 'stale' ? `, as of ${r.report_day ?? 'an unknown day'} (not current)` : ''}
                    </li>
                  ))}
                </ul>
              </div>
            )
          })}
        </>
      )}
    </section>
  )
}

export function ModelOverviewView({ data }: { data: ModelOverview }) {
  return (
    <div>
      <h2 style={{ marginTop: 0 }}>Models: 5D and 15D</h2>
      <p>This page only shows information. Nothing here can approve, switch or train a model.</p>
      {['5', '15'].map((h) => (
        <section key={h}>
          <h3>{h}-day models</h3>
          {(data.horizons[h] ?? []).length === 0 && <p>No approved or frozen {h}-day model found.</p>}
          {(data.horizons[h] ?? []).map((m) => (
            <div className="card" key={m.id}>
              <strong>{m.name}</strong> version {m.version} ({m.algorithm}), looks {m.horizon_days} trading days ahead
              <ul>
                <li>Approval: {m.approval.label}. Approved by: {m.approval.approved_by}.</li>
                <li>Role: {m.approval.role}{m.approval.role_recorded ? '' : ' (worked out from the name, not recorded)'}</li>
                <li>Trained: {String(m.evidence.trained_at)}; examples used: {String(m.evidence.training_samples)}</li>
                <li>
                  Test results: accuracy {String(m.evidence.accuracy)}, precision {String(m.evidence.precision)}, report link:{' '}
                  {String(m.evidence.evaluation_report_link)}
                </li>
                <li>Last scored: {m.last_scored_at === 'never scored' ? m.last_scored_at : when(m.last_scored_at)}</li>
                <li>
                  Brain: {m.brain_usage.label}
                  {m.brain_usage.last_session ? ` (last ${m.brain_usage.last_session})` : ''}
                </li>
              </ul>
            </div>
          ))}
        </section>
      ))}
      <TrainServeView data={data.train_serve} />
      <h3>Scheduled runs</h3>
      {!data.jobs.worker_alive && <p role="alert">The background worker is not reporting, so run times may be missing.</p>}
      <ul>
        {data.jobs.rows.map((j) => (
          <li key={j.id}>
            {j.about}: {j.scheduled ? `${j.schedule ?? 'scheduled'}, next run ${when(j.next_run)}` : 'not scheduled (switched off)'}; last
            started {when(j.last_started_at)}
            {j.last_status ? `, ${j.last_status}` : ''}
          </li>
        ))}
      </ul>
      <h3>Not recorded anywhere yet</h3>
      <ul>
        {data.not_recorded.map((t) => (
          <li key={t}>{t}</li>
        ))}
      </ul>
    </div>
  )
}

export default function AdminModels({ call, onExpired }: { call: AdminCall; onExpired: () => void }) {
  const [data, setData] = useState<ModelOverview | null>(null)
  const [error, setError] = useState<unknown>(null)
  const load = useCallback(() => {
    call<ModelOverview>('/admin/console/models')
      .then(setData)
      .catch((e: { code?: string | null }) => (e.code === 'mfa_required' ? onExpired() : setError(e)))
  }, [call, onExpired])
  useEffect(load, [load])
  if (error != null) return <ErrorBox error={error} />
  if (data === null) return <Loading label="Loading the models…" />
  return (
    <>
      <ModelOverviewView data={data} />
      <AdminScoringData call={call} />
    </>
  )
}
