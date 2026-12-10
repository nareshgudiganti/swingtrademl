import { useCallback, useEffect, useState } from 'react'

import { Empty, ErrorBox, Loading } from '../components/Loading'
import { formatDateTime } from '../lib/format'
import type { AdminCall } from './AdminModules'

// Admin only (#335): who can use what. One list of capabilities: some depend on the plan (Free, Pro), some are one
// switch for everyone. The server decides and enforces; this screen only shows the answer and asks for changes.
// Every change needs a reason and the two-step code, is recorded, and can be undone. Protected ones (anything near
// real orders or model promotion) are shown but never changeable here.
// Shapes: docs/design/capability-registry-contract.md (sections 5 and 6).

type Source = 'default' | 'env' | 'plan_map' | 'legacy_plan'
export type CapabilityRow = {
  id: string
  label: string
  description: string
  group: string
  module: string | null
  kind: 'plan' | 'switch'
  protected: boolean
  /** False for a switch the server alone decides (app.customer_screens): an Admin 'off' would do nothing. Missing = true. */
  override_supported?: boolean
  default: boolean
  env_var: string | null
  deployment: { allowed: boolean; source: Source }
  override: { state: 'off'; reason: string | null; by: string | null; at: string } | null
  plans: Record<string, { allowed: boolean; source: Source }> | null
  routes: string[]
}
export type CapabilityList = { plans: string[]; capabilities: CapabilityRow[] }
export type CapabilityChange = {
  id: number
  ts: string
  actor: string
  action: 'capability.override' | 'capability.plan_map' | 'capability.revert' | string
  target: string
  /** For a plan change that started from an inherited grant the server also sends `effective` (boolean): the access the plan really had. Older servers omit it. */
  before: Record<string, unknown> | null
  /** Never null (contract section 6): inherit is {state: null, reason}, a deleted grant is {allowed: null, source, reason}. */
  after: Record<string, unknown>
}
type Failure = { status?: number; code?: string | null; message?: string }
type Result = { ok: true } | { ok: false; message: string; expired?: boolean }

const PROTECTED =
  "Protected: changed only in code, with a test and the owner's sign-off. It can't be changed from this screen."
const SERVER_OWNED = "This one is set on the server, not here. It can't be changed from this screen."
const NEED_REASON = 'Say why first (a few words is enough).'
const SOURCE_WORDS: Record<string, string> = {
  default: 'normal setting',
  env: 'server setting',
  plan_map: 'set here',
  legacy_plan: 'from the Plans Manager',
}

const planName = (plan: string) => plan.charAt(0).toUpperCase() + plan.slice(1)
const offByYou = (row: CapabilityRow) => row.override?.state === 'off'

/** One plan's answer for one capability, in plain words. The server or an override can keep it off whatever the plan. */
export function planCellText(row: CapabilityRow, plan: string): string {
  if (!row.deployment.allowed) return 'No: off on this server'
  if (offByYou(row)) return 'No: you switched it off'
  const cell = row.plans?.[plan]
  if (!cell) return 'Not set'
  return `${cell.allowed ? 'Yes' : 'No'} (${SOURCE_WORDS[cell.source] ?? cell.source})`
}

/** A switch for everyone, in plain words. */
export function switchStateText(row: CapabilityRow): string {
  if (offByYou(row)) return 'Off for everyone: you switched it off'
  const where = SOURCE_WORDS[row.deployment.source] ?? row.deployment.source
  return `${row.deployment.allowed ? 'On' : 'Off'} for everyone (${where})`
}

/** The first message in a server refusal: a plain string, or the first item of a validation list (FastAPI's 422),
 * without its "Value error, " prefix. Null when there is none. Used by the admin call (AdminUsers.tsx). */
export function firstDetail(detail: unknown): string | null {
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail) && detail.length > 0) {
    const msg = (detail[0] as { msg?: unknown })?.msg
    if (typeof msg === 'string' && msg) return msg.replace(/^Value error, /, '')
  }
  return null
}

/** Plain-English message for a refused change. Exported so the tests can pin each wording. */
export function refusalText(error: Failure): string {
  if (error.status === 409) return `Not changed. ${/set on the server/i.test(error.message ?? '') ? SERVER_OWNED : PROTECTED}`
  if (error.status === 403) return 'Not changed. Only the named owner, signed in with the two-step code, can change who can use what.'
  if (error.status === 404) return 'Not changed. That setting or plan no longer exists. Reload the page.'
  if (error.status === 422) {
    // A bare status line (no message from the server) is no help to the owner.
    const said = error.message && error.message !== 'Unprocessable Entity' ? error.message : null
    return `Not changed. ${said ?? 'The server did not accept this change. Check the reason and try again.'}`
  }
  return 'Not changed. Something went wrong. Try again in a moment.'
}

async function send(call: AdminCall, path: string, init: RequestInit): Promise<Result> {
  try {
    await call(path, init)
    return { ok: true }
  } catch (e) {
    // The two-step code ran out: the screen goes back to the code prompt, like the other admin tabs.
    if ((e as Failure).code === 'mfa_required') return { ok: false, expired: true, message: '' }
    return { ok: false, message: refusalText(e as Failure) }
  }
}

/** The checks the screen makes before it asks the server (the server makes them again). */
function precheck(row: CapabilityRow, reason: string, planChange = false): Result | null {
  if (row.protected) return { ok: false, message: PROTECTED }
  if (planChange && row.kind !== 'plan') return { ok: false, message: "Plans don't apply to this one: it is one switch for everyone." }
  if (reason.trim().length < 3) return { ok: false, message: NEED_REASON }
  return null
}

const base = (id: string) => `/admin/capabilities/${encodeURIComponent(id)}`

/** Switch a capability off for everyone ("off"), or remove that and go back to the normal setting ("inherit"). */
export async function submitOverride(call: AdminCall, row: CapabilityRow, state: 'off' | 'inherit', reason: string): Promise<Result> {
  const refused = precheck(row, reason) ?? (row.override_supported === false ? { ok: false as const, message: SERVER_OWNED } : null)
  if (refused) return refused
  return send(call, `${base(row.id)}/override`, { method: 'PUT', body: JSON.stringify({ state, reason: reason.trim() }) })
}

/** Give a plan this capability (allowed true) or take it away (false). */
export async function submitPlanGrant(call: AdminCall, row: CapabilityRow, plan: string, allowed: boolean, reason: string): Promise<Result> {
  const refused = precheck(row, reason, true)
  if (refused) return refused
  return send(call, `${base(row.id)}/plans/${encodeURIComponent(plan)}`, {
    method: 'PUT',
    body: JSON.stringify({ allowed, reason: reason.trim() }),
  })
}

/** Remove the grant set here, so the plan goes back to its normal answer. */
export async function clearPlanGrant(call: AdminCall, row: CapabilityRow, plan: string, reason: string): Promise<Result> {
  const refused = precheck(row, reason, true)
  if (refused) return refused
  return send(call, `${base(row.id)}/plans/${encodeURIComponent(plan)}?reason=${encodeURIComponent(reason.trim())}`, { method: 'DELETE' })
}

/** Undo one recorded change (the server puts back what was there before it). */
export async function submitRevert(call: AdminCall, auditId: number, reason: string): Promise<Result> {
  if (reason.trim().length < 3) return { ok: false, message: NEED_REASON }
  return send(call, `/admin/capabilities/revert/${auditId}`, { method: 'POST', body: JSON.stringify({ reason: reason.trim() }) })
}

function labelOf(id: string, list: CapabilityList): string {
  return list.capabilities.find((c) => c.id === id)?.label ?? id
}

function whatChanged(target: string, before: Record<string, unknown> | null, after: Record<string, unknown> | null, list: CapabilityList): string {
  const at = target.lastIndexOf('@')
  if (at > 0) {
    const plan = planName(target.slice(at + 1))
    const label = labelOf(target.slice(0, at), list)
    const allowed = after?.allowed
    if (typeof allowed !== 'boolean') return `${plan}: ${label} back to the normal setting`
    const was = before?.allowed
    const wasText =
      typeof was === 'boolean'
        ? was ? 'on' : 'off'
        : typeof before?.effective === 'boolean'
          ? `${before.effective ? 'on' : 'off'}, ${SOURCE_WORDS[String(before?.source ?? 'default')] ?? 'normal setting'})`
          : `the ${SOURCE_WORDS[String(before?.source ?? 'default')] ?? 'normal setting'}`
    return `${plan}: ${label} turned ${allowed ? 'on' : 'off'} (was ${wasText})`
  }
  const label = labelOf(target, list)
  return after?.state === 'off' ? `${label} switched off for everyone` : `${label} back to the normal setting for everyone`
}

/** One line of the history, in plain words, with the reason given. */
export function changeText(change: CapabilityChange, list: CapabilityList): string {
  const reason = typeof change.after?.reason === 'string' && change.after.reason ? ` Why: ${change.after.reason}` : ''
  const what = whatChanged(change.target, change.before, change.after, list)
  if (change.action === 'capability.revert') {
    const of = change.after?.reverts
    return `Undid change ${of ?? ''}: ${what}.${reason}`
  }
  return `${what}.${reason}`
}

/** What pressing Undo puts back, for a plan change. Says on/off only where the server told us (`before.effective` or an
 *  explicit `before.allowed`); otherwise it says "the normal setting" and claims nothing. Null for other changes. */
export function undoPreview(change: CapabilityChange, list: CapabilityList): string | null {
  const at = change.target.lastIndexOf('@')
  if (change.action !== 'capability.plan_map' || at <= 0) return null
  const plan = planName(change.target.slice(at + 1))
  const label = labelOf(change.target.slice(0, at), list)
  const was = change.before?.allowed
  if (typeof was === 'boolean') return `Undoing this puts ${plan}: ${label} back ${was ? 'on' : 'off'}.`
  const eff = change.before?.effective
  if (typeof eff === 'boolean') {
    return `Undoing this puts ${plan}: ${label} back to the normal setting, which is ${eff ? 'on' : 'off'} for ${plan}.`
  }
  return `Undoing this puts ${plan}: ${label} back to the normal setting.`
}

// ---------------------------------------------------------------------------- the screen

type Done = () => void

/** A reason box and the buttons that send the change. Shared by every change on this screen. */
function ReasonForm({
  question,
  actions,
  onCancel,
  note,
}: {
  question: string
  actions: { label: string; run: (reason: string) => Promise<Result> }[]
  onCancel: Done
  note?: string
}) {
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const ok = reason.trim().length >= 3
  return (
    <div style={{ marginTop: 8 }}>
      <label>
        {question} <input value={reason} onChange={(e) => setReason(e.target.value)} maxLength={200} />
      </label>
      {note && <p>{note}</p>}
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 6 }}>
        {actions.map((a) => (
          <button
            key={a.label}
            className="btn"
            disabled={!ok || busy}
            onClick={async () => {
              setBusy(true)
              setMessage('')
              const r = await a.run(reason)
              setBusy(false)
              if (!r.ok && !r.expired) setMessage(r.message)
            }}
          >
            {a.label}
          </button>
        ))}
        <button className="btn-link" onClick={onCancel}>
          Cancel
        </button>
      </div>
      {message && <p role="alert">{message}</p>}
    </div>
  )
}

type Ctx = { call: AdminCall; onChanged: Done; onExpired: Done; plans: string[] }

/** Run a change; on success reload the list, on an expired code go back to the code prompt. */
function finish(ctx: Ctx, close: Done) {
  return (r: Result): Result => {
    if (r.ok) {
      close()
      ctx.onChanged()
    } else if (r.expired) ctx.onExpired()
    return r
  }
}

/** What the owner may do with one plan's grant. "Gets it" is hidden while the server or a switch-off keeps the
 * capability off: the answer would stay No, so offering it would mislead. */
export function planChoices(row: CapabilityRow, plan: string): ('give' | 'take' | 'clear')[] {
  if (row.protected || row.kind !== 'plan') return []
  const out: ('give' | 'take' | 'clear')[] = []
  if (row.deployment.allowed && !offByYou(row)) out.push('give')
  out.push('take')
  if (row.plans?.[plan]?.source === 'plan_map') out.push('clear')
  return out
}

function PlanCell({ row, plan, ctx }: { row: CapabilityRow; plan: string; ctx: Ctx }) {
  const [open, setOpen] = useState(false)
  const choices = planChoices(row, plan)
  const done = finish(ctx, () => setOpen(false))
  return (
    <div>
      <dt style={{ fontWeight: 600 }}>{planName(plan)}</dt>
      <dd style={{ margin: 0 }}>
        {planCellText(row, plan)}{' '}
        {choices.length > 0 && !open && (
          <button className="btn-link" onClick={() => setOpen(true)}>
            Change
          </button>
        )}
        {open && (
          <ReasonForm
            question={`Why change this for ${planName(plan)}?`}
            onCancel={() => setOpen(false)}
            actions={choices.map((c) =>
              c === 'give'
                ? { label: `${planName(plan)} gets it`, run: async (why: string) => done(await submitPlanGrant(ctx.call, row, plan, true, why)) }
                : c === 'take'
                  ? { label: `${planName(plan)} doesn't`, run: async (why: string) => done(await submitPlanGrant(ctx.call, row, plan, false, why)) }
                  : { label: 'Back to the normal setting', run: async (why: string) => done(await clearPlanGrant(ctx.call, row, plan, why)) },
            )}
          />
        )}
      </dd>
    </div>
  )
}

function OverrideControl({ row, ctx }: { row: CapabilityRow; ctx: Ctx }) {
  const [open, setOpen] = useState(false)
  if (row.protected) return null
  if (row.override_supported === false) return null
  const off = offByYou(row)
  // Switching off only narrows. Nothing on this screen can turn on what the server keeps off.
  if (!off && !row.deployment.allowed) return null
  const done = finish(ctx, () => setOpen(false))
  const label = off ? 'Back to the normal setting' : 'Switch off for everyone'
  if (!open) {
    return (
      <button className="btn-link" onClick={() => setOpen(true)}>
        {label}
      </button>
    )
  }
  return (
    <ReasonForm
      question={off ? 'Why switch it back?' : 'Why switch it off for everyone?'}
      note={off ? undefined : 'Nothing is deleted. People stop seeing it until you switch it back.'}
      onCancel={() => setOpen(false)}
      actions={[{ label, run: async (why) => done(await submitOverride(ctx.call, row, off ? 'inherit' : 'off', why)) }]}
    />
  )
}

function CapabilityItem({ row, ctx }: { row: CapabilityRow; ctx: Ctx }) {
  return (
    <li className="card" style={{ marginBottom: 8 }} data-testid={`capability-${row.id}`}>
      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
        <div style={{ minWidth: 0 }}>
          <strong>{row.label}</strong>
          <div>{row.description}</div>
        </div>
        <div>
          {row.kind === 'switch' && <strong>{switchStateText(row)}</strong>} <OverrideControl row={row} ctx={ctx} />
        </div>
      </div>
      {row.protected && <p style={{ margin: '6px 0 0' }}>{PROTECTED}</p>}
      {!row.protected && row.override_supported === false && <p style={{ margin: '6px 0 0' }}>{SERVER_OWNED}</p>}
      {row.kind === 'plan' && (
        <dl style={{ display: 'flex', gap: 24, flexWrap: 'wrap', margin: '8px 0 0' }}>
          {ctx.plans.map((p) => (
            <PlanCell key={p} row={row} plan={p} ctx={ctx} />
          ))}
        </dl>
      )}
      {row.override && (
        <p style={{ margin: '6px 0 0' }}>
          Switched off for everyone by {row.override.by ?? 'the owner'} on {formatDateTime(row.override.at)}
          {row.override.reason ? `: ${row.override.reason}` : ''}.
        </p>
      )}
    </li>
  )
}

function ChangeItem({ change, list, ctx }: { change: CapabilityChange; list: CapabilityList; ctx: Ctx }) {
  const [open, setOpen] = useState(false)
  const done = finish(ctx, () => setOpen(false))
  return (
    <li style={{ marginBottom: 6 }}>
      <span>
        {formatDateTime(change.ts)} · {change.actor} · {changeText(change, list)}
      </span>{' '}
      {!open && (
        <button className="btn-link" onClick={() => setOpen(true)}>
          Undo
        </button>
      )}
      {open && (
        <ReasonForm
          question="Why undo this change?"
          note={undoPreview(change, list) ?? undefined}
          onCancel={() => setOpen(false)}
          actions={[{ label: 'Undo this change', run: async (why) => done(await submitRevert(ctx.call, change.id, why)) }]}
        />
      )}
    </li>
  )
}

export function CapabilityListView({
  data,
  changes,
  call,
  onChanged,
  onExpired = () => {},
  historyUnavailable = false,
}: {
  data: CapabilityList
  changes: CapabilityChange[]
  call: AdminCall
  onChanged: Done
  onExpired?: Done
  historyUnavailable?: boolean
}) {
  const ctx: Ctx = { call, onChanged, onExpired, plans: data.plans }
  const planRows = data.capabilities.filter((c) => c.kind === 'plan')
  const switchRows = data.capabilities.filter((c) => c.kind === 'switch')
  return (
    <div>
      <h2 style={{ marginTop: 0 }}>Who can use what</h2>
      <p>
        Each change needs a reason, is recorded below and can be undone. Changes take effect within a few seconds, with no
        deploy. The owner, and testers while plans are off, can always use everything.
      </p>
      <h3>By plan</h3>
      <ul style={{ listStyle: 'none', padding: 0 }}>
        {planRows.map((row) => (
          <CapabilityItem key={row.id} row={row} ctx={ctx} />
        ))}
      </ul>
      <h3>For everyone</h3>
      <p>These are one switch for the whole app. You can switch it off for everyone or put it back to the normal setting.</p>
      <ul style={{ listStyle: 'none', padding: 0 }}>
        {switchRows.map((row) => (
          <CapabilityItem key={row.id} row={row} ctx={ctx} />
        ))}
      </ul>
      <h3>Recent changes</h3>
      {historyUnavailable ? (
        <p role="alert">The change history could not be loaded just now. The list above is current.</p>
      ) : changes.length === 0 ? (
        <Empty label="No changes recorded yet." />
      ) : (
        <ul style={{ paddingLeft: 18 }} data-testid="capability-history">
          {changes.map((c) => (
            <ChangeItem key={c.id} change={c} list={data} ctx={ctx} />
          ))}
        </ul>
      )}
    </div>
  )
}

export default function AdminCapabilities({ call, onExpired }: { call: AdminCall; onExpired: () => void }) {
  const [data, setData] = useState<CapabilityList | null>(null)
  const [changes, setChanges] = useState<CapabilityChange[]>([])
  const [historyUnavailable, setHistoryUnavailable] = useState(false)
  const [error, setError] = useState<unknown>(null)

  const load = useCallback(() => {
    call<CapabilityList>('/admin/capabilities')
      .then(setData)
      .catch((e: Failure) => (e.code === 'mfa_required' ? onExpired() : setError(e)))
    call<{ changes: CapabilityChange[] }>('/admin/capabilities/audit?limit=50')
      .then((r) => {
        setChanges(r.changes)
        setHistoryUnavailable(false)
      })
      .catch((e: Failure) => (e.code === 'mfa_required' ? onExpired() : setHistoryUnavailable(true)))
  }, [call, onExpired])
  useEffect(load, [load])

  if (error != null) return <ErrorBox error={error} />
  if (data === null) return <Loading label="Loading who can use what…" />
  return (
    <CapabilityListView
      data={data}
      changes={changes}
      call={call}
      onChanged={load}
      onExpired={onExpired}
      historyUnavailable={historyUnavailable}
    />
  )
}
