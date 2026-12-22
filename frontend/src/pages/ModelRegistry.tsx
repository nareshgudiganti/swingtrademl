import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, ApiError } from '../api/client'
import type {
  RegistryCheck,
  LiveRecordGroup,
  RegistryEvaluation,
  RegistryLiveRecord,
  RegistryEvidenceItem,
  RegistryModel,
  RegistryRange,
  RegistrySlot,
  RegistrySlots,
} from '../api/types'
import InputDescriptions from '../components/InputDescriptions'
import { Empty, ErrorBox, Loading } from '../components/Loading'
import { formatDate } from '../lib/format'
import { useIsOwner } from '../lib/plan'

// Model registry, phase 1 (owner only). It shows the nine model slots and what the app already knows about each
// model. The only thing it can change is a slot's research priority, label and note. Saving those does not train,
// activate or switch anything, and nothing else in the app reads them.

const TIER_LABEL: Record<string, string> = { large: 'Large cap', midcap: 'Mid cap', smallcap: 'Small cap' }
const TIERS = ['large', 'midcap', 'smallcap']
const HORIZONS = [15, 10, 5]
const STATUS_LABEL: Record<string, string> = {
  not_started: 'Not started',
  researching: 'Researching',
  paused: 'Paused',
  dropped: 'Dropped',
}

/** Unscored-window reasons the trainer writes, in plain English. Anything else is shown as sent. */
const SKIP_REASON_TEXT: Record<string, string> = {
  'test window has only one class': 'the test period had only one outcome, so no score can be worked out',
  'training window has only one class': 'the training period had only one outcome, so no model could be fitted',
}

function skippedText(reason: string | null): string {
  return reason ? `not scored (${SKIP_REASON_TEXT[reason] ?? reason})` : 'not scored'
}

/** A metric nobody measured says so in words. It is never shown as zero. */
export function metricText(item: RegistryEvidenceItem, digits = 3): string {
  if (item.value === null || item.value === undefined) return item.note ?? 'Not measured'
  // The backend returns null for a fill-in, so a note next to a number is always an ambiguity label: show it.
  return item.note ? `${item.value.toFixed(digits)} (${item.note})` : item.value.toFixed(digits)
}

function strategiesText(m: RegistryModel): string {
  if (m.active_strategies === null) return 'Unknown (strategies could not be read)'
  if (m.active_strategies.length === 0) return 'None. No switched-on strategy names this model.'
  return m.active_strategies.map((s) => `${s.strategy} (${s.mode}, ${s.execution_mode})`).join(', ')
}

/** Plain-English meaning of each recorded role (backend `services/model_registry.py` ROLES). */
const ROLE_MEANING: Record<'fold' | 'final' | 'prod', string> = {
  fold: 'one slice of a history test',
  final: 'frozen after a passed history test',
  prod: 'marked as the production model',
}

/** The role the registry API returns. A role read only from the model's name is labelled as not recorded. */
function roleText(r: RegistryModel['role']): string {
  if (r.role === 'unmarked') return 'Role: not recorded'
  const meaning = ROLE_MEANING[r.role]
  return r.recorded ? `Role: ${r.role} (${meaning})` : `Role: ${r.role} (${meaning}; from the name, not recorded)`
}

/** A recorded role is a plain fact, so it gets the neutral grey badge (green would read as "good"); a role that is not recorded is flagged amber. */
function roleBadgeClass(r: RegistryModel['role']): string {
  return r.recorded && r.role !== 'unmarked' ? 'badge badge-off' : 'badge badge-watch'
}

type ModelCard = NonNullable<RegistryModel['provenance']['card']>

function codeVersionText(c: ModelCard): string {
  if (!c.git_sha) return 'Not recorded'
  const changes =
    c.git_dirty === null ? 'uncommitted changes not recorded' : c.git_dirty ? 'had uncommitted changes' : 'no uncommitted changes'
  return `${c.git_sha.slice(0, 10)} · ${changes}`
}

function librariesText(libs: ModelCard['libraries']): string {
  const entries = Object.entries(libs ?? {})
  if (entries.length === 0) return 'Not recorded'
  return entries.map(([name, v]) => `${name} ${v ?? 'not installed'}`).join(' · ')
}

const CARD_SOURCE_TEXT = { row: "The model's registry record", file: 'A separate file kept beside the model file' } as const

/** The model card kept in the registry record, or in a file beside the model (V2-M03-T04 G1, S-B). Read-only; never guessed. */
function CardRows({ card, source }: { card: RegistryModel['provenance']['card']; source?: 'row' | 'file' | null }) {
  if (card === null)
    return (
      <>
        <dt className="muted">Model card</dt>
        <dd style={{ margin: 0 }}>Not recorded: no card is stored with this model, in its record or in a file beside it.</dd>
      </>
    )
  return (
    <>
      <dt className="muted">Model card kept in</dt>
      <dd style={{ margin: 0 }}>{source ? CARD_SOURCE_TEXT[source] : NOT_RECORDED}</dd>
      <dt className="muted">Code version</dt>
      <dd style={{ margin: 0 }}>{codeVersionText(card)}</dd>
      <dt className="muted">Feature code fingerprint</dt>
      <dd style={{ margin: 0 }}>{card.feature_code_sha256 ? card.feature_code_sha256.slice(0, 10) : 'Not recorded'}</dd>
      <dt className="muted">Libraries</dt>
      <dd style={{ margin: 0 }}>{librariesText(card.libraries)}</dd>
      <dt className="muted">Random seed</dt>
      <dd style={{ margin: 0 }}>{card.seed ?? 'Not recorded'}</dd>
    </>
  )
}

const NOT_RECORDED = 'Not recorded'

function num(v: number | null, digits = 3): string {
  return v === null ? NOT_RECORDED : v.toFixed(digits)
}

function pct(v: number | null): string {
  return v === null ? NOT_RECORDED : `${(v * 100).toFixed(1)}%`
}

function whole(v: number | null): string {
  return v === null ? NOT_RECORDED : v.toLocaleString('en-US')
}

function range(r: RegistryRange | null, f: (v: number) => string): string {
  return r === null ? NOT_RECORDED : `lowest ${f(r.min)} · middle ${f(r.median)} · highest ${f(r.max)}`
}

/** A value with its check: a fill-in shows only why, an ambiguous number keeps its label, a measured one shows plain. */
function checkedText(v: number | null, check: RegistryCheck | undefined, fmt: (v: number | null) => string): string {
  if (check?.status === 'placeholder') return check.reason ?? NOT_RECORDED
  if (check?.status === 'ambiguous' && v !== null) return `${fmt(v)} (${check.reason ?? 'may be a fill-in'})`
  return fmt(v)
}

/** The per-window precision spread, with how many windows it covers (only measured window values count). */
function precisionWindowsText(wf: RegistryEvaluation['walk_forward']): string {
  // With checks, only measured values count; an older server sends none, and a stored value then counts as before.
  const k = wf.folds.filter(
    (f) => f.scored && f.precision !== null && (!f.checks || f.checks.precision?.status === 'measured'),
  ).length
  if (wf.spread.precision === null || k === 0) return NOT_RECORDED
  return `${range(wf.spread.precision, (v) => pct(v))} (from ${k} ${k === 1 ? 'window' : 'windows'})`
}

function dayText(v: string | null): string {
  return v ? formatDate(v) : NOT_RECORDED
}

function precisionText(p: RegistryEvaluation['at_threshold'], check?: RegistryCheck): string {
  // A stored number flagged ambiguous keeps its label even when the count says no calls (contradictory row).
  if (check?.status === 'ambiguous' && p.precision !== null) return `${pct(p.precision)} (${check.reason ?? 'may be a fill-in'})`
  if (p.n_signals === 0) return 'No confident calls were made in this test'
  if (check?.status === 'placeholder') return check.reason ?? NOT_RECORDED
  if (p.precision === null) return NOT_RECORDED
  const base = `${pct(p.precision)} of ${p.n_signals === null ? 'an unrecorded number of' : whole(p.n_signals)} confident calls were right`
  return p.interval_95
    ? `${base} · 95% range ${pct(p.interval_95.low)} to ${pct(p.interval_95.high)}`
    : `${base} · range not available`
}

/** The model's own stored history test, shown with its sample sizes and doubt. No verdict, no advice (V2-M03-T02). */
function HistoryTest({ e }: { e: RegistryEvaluation }) {
  const wf = e.walk_forward
  const row = (label: string, value: string) => (
    <>
      <dt className="muted">{label}</dt>
      <dd style={{ margin: 0 }}>{value}</dd>
    </>
  )
  return (
    <div data-testid="history-test" style={{ marginTop: 6 }}>
      <div className="muted">History test (one past period, as stored with this model)</div>
      <dl style={{ margin: '4px 0', display: 'grid', gridTemplateColumns: 'minmax(120px,170px) 1fr', gap: '2px 10px' }}>
        {row('Test period', e.test_start || e.test_end ? `${dayText(e.test_start)} to ${dayText(e.test_end)}` : NOT_RECORDED)}
        {row('Test rows', whole(e.n_test))}
        {row('Training rows', whole(e.n_train))}
        {row('Gap before test', e.embargo_days === null ? NOT_RECORDED : `${e.embargo_days} trading days`)}
        {row('Data cut-off', dayText(e.asof_cutoff))}
        {row('Confidence line', num(e.threshold, 2))}
        {row('Confident calls', precisionText(e.at_threshold, e.checks?.at_threshold_precision))}
        {row('Accuracy', pct(e.held_out.accuracy))}
        {row('Precision (standard cut-off)', checkedText(e.held_out.precision, e.checks?.held_out_precision, pct))}
        {row('Recall', pct(e.held_out.recall))}
        {row('F1 score', num(e.held_out.f1))}
        {row('AUC', checkedText(e.held_out.roc_auc, e.checks?.held_out_roc_auc, (v) => num(v)))}
        {row(
          'Rolling test windows',
          wf.n_folds === 0 ? NOT_RECORDED : `${wf.n_scored} of ${wf.n_folds} scored`,
        )}
        {wf.n_scored > 0 && (
          <>
            {row('Rows per window', range(wf.spread.n_test, whole2))}
            {row('AUC per window', range(wf.spread.roc_auc, (v) => v.toFixed(3)))}
            {row('Precision per window', precisionWindowsText(wf))}
          </>
        )}
      </dl>
      {wf.folds.length > 0 && (
        <ul style={{ margin: '2px 0 4px', paddingLeft: 18 }}>
          {wf.folds.map((f, i) => (
            <li key={i}>
              Window {f.fold ?? '?'}: {f.scored ? `${whole(f.n_test)} rows · AUC ${checkedText(f.roc_auc, f.checks?.roc_auc, (v) => num(v))} · ${precisionText(f, f.checks?.precision)}` : skippedText(f.skipped_reason)}
            </li>
          ))}
        </ul>
      )}
      <div className="muted" style={{ fontSize: 12 }}>
        Limits: this is one past period, not a live result. Few rows or few confident calls give a wide range. The
        range treats each confident call as separate; calls on the same days or over overlapping periods tend to move
        together, so the true range is wider. A different version of this model may behave differently.
      </div>
    </div>
  )
}

const LIVE_ASKED: Record<string, string> = {
  barrier: 'Asked: reach the target before the stop',
  endpoint: 'Asked: be at or above the target when the time is up',
}

function liveRangeText(shown: boolean, days: number, min: number, r: { low: number; high: number } | null): string {
  if (!shown || r === null) return `Not enough days yet (${days} of ${min})`
  return `Range, at least this uncertain: ${(r.low * 100).toFixed(1)}% to ${(r.high * 100).toFixed(1)}%`
}

/** k of n. The percentage appears only once there are enough separate days; before that the counts stand alone. */
function liveShareText(s: { n: number; k: number; share: number | null }, enoughDays: boolean): string {
  if (s.share === null) return NOT_RECORDED
  return enoughDays ? `${s.k} of ${s.n} (${(s.share * 100).toFixed(1)}%)` : `${s.k} of ${s.n}`
}

function LiveGroup({ g, min }: { g: LiveRecordGroup; min: number }) {
  const row = (label: string, value: string) => (
    <>
      <dt className="muted">{label}</dt>
      <dd style={{ margin: 0 }}>{value}</dd>
    </>
  )
  return (
    <div data-testid="live-group" style={{ marginTop: 4 }}>
      <div>{LIVE_ASKED[g.label_kind] ?? `Asked: ${g.label_kind}`}</div>
      <dl style={{ margin: '4px 0', display: 'grid', gridTemplateColumns: 'minmax(160px,260px) 1fr', gap: '2px 10px' }}>
        {row('Calls graded', g.graded === 0 ? NOT_RECORDED : `${g.graded.toLocaleString('en-US')} on ${g.days} separate prediction days`)}
        {row('Calls that matched the outcome (yes and no calls together)', liveShareText(g.matched, g.range_shown))}
        {g.graded > 0 && row('Range for that', liveRangeText(g.range_shown, g.days, min, g.matched.range))}
        {row('Yes calls that reached the target', liveShareText(g.yes_calls, g.yes_calls.days >= min))}
        {g.yes_calls.n > 0 && row('Range for that', liveRangeText(g.yes_calls.days >= min, g.yes_calls.days, min, g.yes_calls.range))}
        {row('Waiting for the horizon to end', g.waiting.toLocaleString('en-US'))}
        {row('Horizon ended but not graded yet', `${g.ended_not_graded.toLocaleString('en-US')} (a data note, not a model result)`)}
      </dl>
    </div>
  )
}

/** The calls this model actually made and later graded. Counts and ranges only: no verdict, colour or advice. */
function LiveRecord({ rec }: { rec: RegistryLiveRecord | null | undefined }) {
  return (
    <div data-testid="live-record" style={{ marginTop: 6 }}>
      <div className="muted">Live record (the calls this model really made, once their time was up)</div>
      {!rec || rec.groups.length === 0 ? (
        <div>{NOT_RECORDED}: no stored calls for this model yet.</div>
      ) : (
        rec.groups.map((g) => <LiveGroup key={g.label_kind} g={g} min={rec.min_days} />)
      )}
      <div className="muted" style={{ fontSize: 12 }}>
        Limits: most calls are "no", so a match across all calls mostly counts correct "no" calls; the yes-call line is the one
        about picks. "Yes" here means a score of 0.5 or more, which is not the confidence line used for trades. The range treats
        each call as separate, but many stocks are scored on the same day, nearby days overlap and one market move decides many
        calls, so the true range is wider; it is not a forecast. A range appears only from {rec?.min_days ?? 20} separate prediction
        days. These results cover the market periods the model has run in, which may differ from its history test; the two answer
        different questions and are not compared.
      </div>
    </div>
  )
}

function whole2(v: number): string {
  return Math.round(v).toLocaleString('en-US')
}

function ModelBlock({ m, forward }: { m: RegistryModel; forward: string | null }) {
  const p = m.provenance
  const h = m.evidence.historical
  return (
    <div style={{ borderTop: '1px solid var(--border, #ddd)', paddingTop: 8, marginTop: 8, fontSize: 13 }}>
      <div>
        <strong>
          #{p.model_id} {p.name} {p.version}
        </strong>{' '}
        <span className="badge badge-off">Registry status: {m.registry_status}</span>{' '}
        <span className={roleBadgeClass(m.role)}>{roleText(m.role)}</span>
      </div>
      <div className="muted">
        Asks: reach +{((p.target_return_pct ?? 0) * 100).toFixed(0)}% within {p.horizon_days} days
        {p.stop_return_pct ? ` before −${(p.stop_return_pct * 100).toFixed(0)}%` : ''} · {p.label_kind ?? 'Unknown'}
      </div>
      <dl style={{ margin: '6px 0', display: 'grid', gridTemplateColumns: 'minmax(120px,170px) 1fr', gap: '2px 10px' }}>
        <dt className="muted">Used by strategies</dt>
        <dd style={{ margin: 0 }}>{strategiesText(m)}</dd>
        <dt className="muted">Inputs</dt>
        <dd style={{ margin: 0 }}>
          {p.n_inputs ?? 'Unknown'}
          {p.inputs_fingerprint ? ` · list fingerprint ${p.inputs_fingerprint.slice(0, 10)}` : ''}
        </dd>
        <dt className="muted">Training stocks</dt>
        <dd style={{ margin: 0 }}>
          {p.n_training_symbols ?? 'Unknown'}
          {p.training_universe_fingerprint ? ` · fingerprint ${p.training_universe_fingerprint.slice(0, 10)}` : ''}
        </dd>
        <dt className="muted">Trained until</dt>
        <dd style={{ margin: 0 }}>{p.train_end ? formatDate(p.train_end) : 'Unknown'}</dd>
        <dt className="muted">Calibration</dt>
        <dd style={{ margin: 0 }}>{p.calibration}</dd>
        <dt className="muted">Model file fingerprint</dt>
        <dd style={{ margin: 0, overflowWrap: 'anywhere' }}>{p.model_file_fingerprint}</dd>
        <CardRows card={p.card} source={p.card_source} />
      </dl>
      <InputDescriptions items={p.input_descriptions} />
      <div>
        <div className="muted">Historical evidence</div>
        <ul style={{ margin: '2px 0 6px', paddingLeft: 18 }}>
          <li>
            {h.held_out_auc.label}: <strong>{metricText(h.held_out_auc)}</strong>
          </li>
          <li>
            {h.precision_at_threshold.label}: <strong>{metricText(h.precision_at_threshold)}</strong>
          </li>
          <li>
            {h.top5_ranking.label}: <strong>{metricText(h.top5_ranking)}</strong>
          </li>
          <li>
            {h.net_return_after_costs.label}: <strong>{metricText(h.net_return_after_costs)}</strong>
          </li>
          <li>
            {h.drawdown.label}: <strong>{metricText(h.drawdown)}</strong>
          </li>
        </ul>
        <HistoryTest e={p.evaluation} />
        <LiveRecord rec={p.live_record} />
        <div className="muted">Forward evidence (kept separate)</div>
        <div>{forward ?? 'Not measured: no forward test for this slot'}</div>
      </div>
    </div>
  )
}

function SlotCard({ slot, statuses, forward }: { slot: RegistrySlot; statuses: string[]; forward: string | null }) {
  const queryClient = useQueryClient()
  const [status, setStatus] = useState(slot.research_status)
  const [priority, setPriority] = useState(slot.priority === null ? '' : String(slot.priority))
  const [note, setNote] = useState(slot.note ?? '')
  const [message, setMessage] = useState<string | null>(null)

  const save = useMutation({
    mutationFn: () =>
      api.modelRegistryChange(slot.slot_key, {
        expected_version: slot.version,
        research_status: status,
        priority: priority === '' ? null : Number(priority),
        note: note.trim() === '' ? null : note,
      }),
    onSuccess: () => {
      setMessage('Saved. Nothing was started or switched.')
      void queryClient.invalidateQueries({ queryKey: ['modelRegistry'] })
    },
    onError: (err) => {
      if (err instanceof ApiError && err.status === 409) {
        setMessage('Someone else changed this slot. The latest values are loaded; check them and save again.')
        void queryClient.invalidateQueries({ queryKey: ['modelRegistry'] })
      } else {
        setMessage(err instanceof Error ? err.message : 'Could not save.')
      }
    },
  })

  return (
    <div className="card" style={{ minWidth: 0 }}>
      <div className="between" style={{ gap: 8, flexWrap: 'wrap' }}>
        <strong>
          {slot.horizon_days}-day · {TIER_LABEL[slot.cap_tier] ?? slot.cap_tier}
        </strong>
        <span className="badge badge-on">{slot.priority === null ? 'Unranked' : `Priority ${slot.priority}`}</span>
      </div>
      <div className="muted" style={{ fontSize: 12 }}>
        Order {slot.rank} of 9 · {slot.models.length === 0 ? 'no model yet' : `${slot.models.length} model version(s)`}
      </div>
      <div style={{ display: 'grid', gap: 6, marginTop: 8 }}>
        <label htmlFor={`status-${slot.slot_key}`} className="muted" style={{ fontSize: 12 }}>
          Research status (a label only)
        </label>
        <select id={`status-${slot.slot_key}`} value={status} onChange={(e) => setStatus(e.target.value)}>
          {statuses.map((s) => (
            <option key={s} value={s}>
              {STATUS_LABEL[s] ?? s}
            </option>
          ))}
        </select>
        <label htmlFor={`priority-${slot.slot_key}`} className="muted" style={{ fontSize: 12 }}>
          Research priority (1 = first)
        </label>
        <select id={`priority-${slot.slot_key}`} value={priority} onChange={(e) => setPriority(e.target.value)}>
          <option value="">Unranked</option>
          {[1, 2, 3, 4, 5, 6, 7, 8, 9].map((n) => (
            <option key={n} value={n}>
              {n}
            </option>
          ))}
        </select>
        <label htmlFor={`note-${slot.slot_key}`} className="muted" style={{ fontSize: 12 }}>
          Note
        </label>
        <textarea
          id={`note-${slot.slot_key}`}
          rows={2}
          maxLength={2000}
          value={note}
          onChange={(e) => setNote(e.target.value)}
        />
        <button type="button" onClick={() => save.mutate()} disabled={save.isPending}>
          {save.isPending ? 'Saving…' : 'Save research notes'}
        </button>
        <div className="muted" style={{ fontSize: 12 }}>
          Saving does not start training, activate a model or change any trading.
          {slot.updated_by ? ` Last changed by ${slot.updated_by}${slot.updated_at ? ` on ${formatDate(slot.updated_at)}` : ''}.` : ''}
        </div>
        {message && <div className="banner banner-warn">{message}</div>}
      </div>
      {slot.models.map((m) => (
        <ModelBlock key={m.provenance.model_id} m={m} forward={slot.horizon_days === 5 ? forward : null} />
      ))}
    </div>
  )
}

/** The board itself: pure display of what the API returned, plus the per-slot research controls. */
export function RegistryBoard({ data, forward }: { data: RegistrySlots; forward: string | null }) {
  const byKey = new Map(data.slots.map((s) => [s.slot_key, s]))
  return (
    <div style={{ display: 'grid', gap: 16 }}>
      <div className="banner banner-warn">
        {data.status_note} Only the owner sees this page. It does not train or activate anything, and the brain and the
        trading bot do not read it.
      </div>
      <div className="muted" style={{ fontSize: 13 }}>
        Order: {data.ordering}.
      </div>
      {HORIZONS.map((h) => (
        <div
          key={h}
          style={{ display: 'grid', gap: 12, gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))' }}
        >
          {TIERS.map((t) => {
            const slot = byKey.get(`${h}d-${t}`)
            return slot ? (
              <SlotCard
                key={`${slot.slot_key}:${slot.version}`}
                slot={slot}
                statuses={data.statuses}
                forward={forward}
              />
            ) : null
          })}
        </div>
      ))}
      <section>
        <h3 style={{ marginBottom: 4 }}>Unassigned models (read only)</h3>
        <p className="muted" style={{ marginTop: 0 }}>
          Models whose name or horizon is not on the verified list. They are never guessed into a size group.
        </p>
        {data.unassigned.length === 0 ? (
          <Empty label="No unassigned models." />
        ) : (
          <div className="card">
            {data.unassigned.map((m) => (
              <ModelBlock key={m.provenance.model_id} m={m} forward={null} />
            ))}
          </div>
        )}
      </section>
    </div>
  )
}

/** One honest line about the 5-day test; never invents a verdict. */
export function forwardText(report: { runs: unknown[]; verdict?: { state?: string } } | undefined): string | null {
  if (!report) return null
  if (!report.runs || report.runs.length === 0) return 'Not measured yet: the 5-day test has not recorded a run.'
  return `5-day test (see its own report for details): ${report.verdict?.state ?? 'no verdict yet'}`
}

function OwnerGate({ children }: { children: React.ReactNode }) {
  const { isOwner, loading } = useIsOwner()
  if (loading) return <Loading label="Checking owner access…" />
  if (!isOwner) {
    return (
      <div className="card">
        <h2 style={{ marginTop: 0 }}>Owner access required</h2>
        <p>The model registry is visible to the app owner only.</p>
      </div>
    )
  }
  return <>{children}</>
}

function Loaded() {
  const registry = useQuery({ queryKey: ['modelRegistry'], queryFn: api.modelRegistrySlots })
  const h05 = useQuery({ queryKey: ['h05Report'], queryFn: api.h05Report, retry: false })
  if (registry.isLoading) return <Loading label="Loading the model registry…" />
  if (registry.error) return <ErrorBox error={registry.error} />
  if (!registry.data) return <Empty label="Nothing to show." />
  return <RegistryBoard data={registry.data} forward={h05.isError ? 'Not available right now' : forwardText(h05.data)} />
}

export default function ModelRegistry() {
  return (
    <div style={{ display: 'grid', gap: 12 }}>
      <div>
        <h2 style={{ marginBottom: 2 }}>Model registry</h2>
        <p className="muted" style={{ marginTop: 0 }}>
          Nine slots: {[...HORIZONS].reverse().slice(0, -1).join(', ')} and {HORIZONS[0]} trading days across large, mid and small caps. Nine is the most, not a target.
        </p>
      </div>
      <OwnerGate>
        <Loaded />
      </OwnerGate>
    </div>
  )
}
