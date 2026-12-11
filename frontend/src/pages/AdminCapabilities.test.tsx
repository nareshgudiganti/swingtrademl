// #335: the admin screen for the capability registry (who can use what). Built against
// docs/design/capability-registry-contract.md; every server answer here is fictional.
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import adminSource from './AdminUsers.tsx?raw'
import {
  CapabilityListView,
  changeText,
  clearPlanGrant,
  firstDetail,
  planChoices,
  planCellText,
  refusalText,
  submitOverride,
  submitPlanGrant,
  submitRevert,
  switchStateText,
  undoPreview,
  type CapabilityChange,
  type CapabilityList,
  type CapabilityRow,
} from './AdminCapabilities'
import type { AdminCall } from './AdminModules'

const sizing: CapabilityRow = {
  id: 'picks.sizing',
  label: 'Suggested quantity and ₹ amount',
  description: "Splits a budget the user types in across today's picks.",
  group: 'Picks',
  module: null,
  kind: 'plan',
  protected: false,
  default: true,
  env_var: null,
  deployment: { allowed: true, source: 'default' },
  override: null,
  plans: { free: { allowed: false, source: 'default' }, pro: { allowed: true, source: 'plan_map' } },
  routes: ['GET /signals/top-picks'],
}
const signup: CapabilityRow = {
  id: 'account.open_signup',
  label: 'Open sign-up',
  description: 'Anyone can create an account without an invite.',
  group: 'Account',
  module: null,
  kind: 'switch',
  protected: false,
  default: false,
  env_var: 'ALLOW_SIGNUP',
  deployment: { allowed: true, source: 'env' },
  override: null,
  plans: null,
  routes: [],
}
const realOrders: CapabilityRow = {
  ...signup,
  id: 'orders.real_holdings',
  label: 'Real orders from My Holdings',
  description: 'Buy and sell real holdings from the app.',
  group: 'Orders',
  protected: true,
  env_var: 'ALLOW_REAL_HOLDINGS_ORDERS',
  deployment: { allowed: false, source: 'default' },
}
const LIST: CapabilityList = { plans: ['free', 'pro'], capabilities: [sizing, signup, realOrders] }
const CHANGES: CapabilityChange[] = [
  {
    id: 9182,
    ts: '2026-12-09T10:04:11+05:30',
    actor: 'owner',
    action: 'capability.plan_map',
    target: 'picks.sizing@free',
    before: { allowed: null, source: 'default' },
    after: { allowed: true, source: 'plan_map', reason: 'trial: sizing for Free' },
  },
  {
    id: 9183,
    ts: '2026-12-09T11:00:00+05:30',
    actor: 'owner',
    action: 'capability.override',
    target: 'account.open_signup',
    before: { state: null, reason: null },
    after: { state: 'off', reason: 'too many sign-ups' },
  },
]

type Sent = { path: string; init?: RequestInit }
function fakeCall(fail?: { status?: number; code?: string | null; message?: string }) {
  const sent: Sent[] = []
  const call = (async (path: string, init?: RequestInit) => {
    sent.push({ path, init })
    if (fail) throw fail
    return sizing
  }) as AdminCall
  return { call, sent }
}
const body = (s: Sent) => JSON.parse(String(s.init?.body))
const view = (data: CapabilityList, changes: CapabilityChange[] = []) =>
  renderToStaticMarkup(<CapabilityListView data={data} changes={changes} call={fakeCall().call} onChanged={() => {}} />)

describe('plain words for what each person gets (#335)', () => {
  it('says yes or no per plan and where the answer comes from', () => {
    expect(planCellText(sizing, 'free')).toBe('No (normal setting)')
    expect(planCellText(sizing, 'pro')).toBe('Yes (set here)')
    expect(planCellText({ ...sizing, plans: { ...sizing.plans!, free: { allowed: true, source: 'legacy_plan' } } }, 'free')).toBe(
      'Yes (from the Plans Manager)',
    )
  })

  it('a plan grant never reads as yes when the server or an override keeps the capability off', () => {
    expect(planCellText({ ...sizing, deployment: { allowed: false, source: 'env' } }, 'pro')).toBe('No: off on this server')
    expect(planCellText({ ...sizing, override: { state: 'off', reason: 'x', by: 'owner', at: '2026-12-09T10:00:00+05:30' } }, 'pro')).toBe(
      'No: you switched it off',
    )
  })

  it('describes a switch for everyone in plain words, and a protected one as fixed', () => {
    expect(switchStateText(signup)).toBe('On for everyone (server setting)')
    expect(switchStateText({ ...signup, deployment: { allowed: false, source: 'default' } })).toBe('Off for everyone (normal setting)')
    expect(switchStateText({ ...signup, override: { state: 'off', reason: 'x', by: 'owner', at: '2026-12-09T10:00:00+05:30' } })).toBe(
      'Off for everyone: you switched it off',
    )
    expect(switchStateText(realOrders)).toBe('Off for everyone (normal setting)')
  })
})

describe('changes go to the server with a reason and the two-step code (#335)', () => {
  it('switching off sends state off with the reason; clearing sends inherit', async () => {
    const { call, sent } = fakeCall()
    expect(await submitOverride(call, signup, 'off', ' too many sign-ups ')).toEqual({ ok: true })
    expect(await submitOverride(call, signup, 'inherit', 'back to normal')).toEqual({ ok: true })
    expect(sent.map((s) => [s.path, s.init?.method])).toEqual([
      ['/admin/capabilities/account.open_signup/override', 'PUT'],
      ['/admin/capabilities/account.open_signup/override', 'PUT'],
    ])
    expect(body(sent[0]!)).toEqual({ state: 'off', reason: 'too many sign-ups' })
    expect(body(sent[1]!)).toEqual({ state: 'inherit', reason: 'back to normal' })
  })

  it('a plan grant is a PUT with allowed; going back to the inherited grant is a DELETE with the reason in the query', async () => {
    const { call, sent } = fakeCall()
    await submitPlanGrant(call, sizing, 'free', true, 'Free gets sizing')
    await clearPlanGrant(call, sizing, 'free', 'trial over')
    expect(sent[0]!.path).toBe('/admin/capabilities/picks.sizing/plans/free')
    expect(sent[0]!.init?.method).toBe('PUT')
    expect(body(sent[0]!)).toEqual({ allowed: true, reason: 'Free gets sizing' })
    expect(sent[1]!.path).toBe('/admin/capabilities/picks.sizing/plans/free?reason=trial%20over')
    expect(sent[1]!.init?.method).toBe('DELETE')
  })

  it('undo posts the audit row id with a reason', async () => {
    const { call, sent } = fakeCall()
    expect(await submitRevert(call, 9182, 'mistake')).toEqual({ ok: true })
    expect(sent[0]!.path).toBe('/admin/capabilities/revert/9182')
    expect(sent[0]!.init?.method).toBe('POST')
    expect(body(sent[0]!)).toEqual({ reason: 'mistake' })
  })

  it('refuses, without asking the server, a change to a protected capability or one with no reason', async () => {
    const { call, sent } = fakeCall()
    const prot = await submitOverride(call, realOrders, 'off', 'a good reason')
    expect(prot.ok).toBe(false)
    expect(!prot.ok && prot.message).toMatch(/protected/i)
    const short = await submitPlanGrant(call, sizing, 'free', true, ' a ')
    expect(!short.ok && short.message).toBe('Say why first (a few words is enough).')
    expect(sent).toEqual([])
  })

  it('a plan grant on an everyone-switch is refused before it is sent', async () => {
    const { call, sent } = fakeCall()
    const r = await submitPlanGrant(call, signup, 'free', true, 'a good reason')
    expect(r.ok).toBe(false)
    expect(sent).toEqual([])
  })

  it('an expired two-step code sends the screen back to the code prompt', async () => {
    const { call } = fakeCall({ status: 401, code: 'mfa_required', message: 'Enter your code' })
    expect(await submitOverride(call, signup, 'off', 'a good reason')).toEqual({ ok: false, expired: true, message: '' })
  })

  it('turns each refusal into plain words', () => {
    expect(refusalText({ status: 409 })).toMatch(/protected/i)
    expect(refusalText({ status: 404 })).toBe('Not changed. That setting or plan no longer exists. Reload the page.')
    expect(refusalText({ status: 422, message: 'Plans do not apply to this switch.' })).toBe('Not changed. Plans do not apply to this switch.')
    expect(refusalText({ status: 403 })).toMatch(/two-step code/)
    expect(refusalText({ status: 500 })).toBe('Not changed. Something went wrong. Try again in a moment.')
  })

  it('a switch the server owns is not offered, is refused before asking, and a server 409 reads as plain words (#800 L1)', async () => {
    const serverOwned: CapabilityRow = { ...signup, id: 'app.customer_screens', label: 'Customer screens', override_supported: false }
    const { call, sent } = fakeCall()
    const r = await submitOverride(call, serverOwned, 'off', 'a good reason')
    expect(r).toEqual({ ok: false, message: expect.stringMatching(/set on the server, not here/) })
    expect(sent).toEqual([])
    const refused = refusalText({ status: 409, message: '“Customer screens” is set on the server, not in Admin.' })
    expect(refused).toMatch(/set on the server, not here/)
    expect(refused).not.toMatch(/protected/i)
  })

  it('a validation refusal shows the first message the server gave, never the bare status line (#789 L1)', () => {
    const list = [{ loc: ['body', 'reason'], msg: 'String should have at least 3 characters', type: 'string_too_short' }]
    expect(firstDetail(list)).toBe('String should have at least 3 characters')
    expect(firstDetail([{ msg: 'Value error, state must be off or inherit' }])).toBe('state must be off or inherit')
    expect(firstDetail('plain text')).toBe('plain text')
    expect(firstDetail({ message: 'x' })).toBeNull()
    expect(firstDetail([])).toBeNull()
    expect(refusalText({ status: 422, message: 'Unprocessable Entity' })).toBe(
      'Not changed. The server did not accept this change. Check the reason and try again.',
    )
    expect(refusalText({ status: 422 })).toBe('Not changed. The server did not accept this change. Check the reason and try again.')
  })

  it('the admin call reads a list-shaped detail through the same helper', () => {
    expect(adminSource).toContain('const listed = firstDetail(body.detail)')
  })
})

describe('the choices offered for one plan (#789 N2)', () => {
  it('offers give and take, plus back to normal only for a grant set here', () => {
    expect(planChoices(sizing, 'free')).toEqual(['give', 'take'])
    expect(planChoices(sizing, 'pro')).toEqual(['give', 'take', 'clear'])
  })

  it('does not offer "gets it" while the server or a switch-off keeps the capability off', () => {
    expect(planChoices({ ...sizing, deployment: { allowed: false, source: 'env' } }, 'free')).toEqual(['take'])
    const off = { ...sizing, override: { state: 'off' as const, reason: 'x', by: 'owner', at: '2026-12-09T10:00:00+05:30' } }
    expect(planChoices(off, 'pro')).toEqual(['take', 'clear'])
  })

  it('offers nothing for a protected capability', () => {
    expect(planChoices({ ...sizing, protected: true }, 'free')).toEqual([])
  })
})

describe('the change history (#335)', () => {
  it('says each change in plain words with its reason, using the capability labels', () => {
    expect(changeText(CHANGES[0]!, LIST)).toBe('Free: Suggested quantity and ₹ amount turned on (was the normal setting). Why: trial: sizing for Free')
    expect(changeText(CHANGES[1]!, LIST)).toBe('Open sign-up switched off for everyone. Why: too many sign-ups')
  })

  it("reads the backend's final shapes: state null for back-to-normal, and allowed null plus the inherited source for a removed grant", () => {
    const backToNormal: CapabilityChange = {
      ...CHANGES[1]!,
      id: 9184,
      before: { state: 'off', reason: 'too many sign-ups' },
      after: { state: null, reason: 'weekend over' },
    }
    expect(changeText(backToNormal, LIST)).toBe('Open sign-up back to the normal setting for everyone. Why: weekend over')
    const removedGrant: CapabilityChange = {
      ...CHANGES[0]!,
      id: 9185,
      before: { allowed: true, source: 'plan_map' },
      after: { allowed: null, source: 'legacy_plan', reason: 'trial over' },
    }
    expect(changeText(removedGrant, LIST)).toBe('Free: Suggested quantity and ₹ amount back to the normal setting. Why: trial over')
  })

  it('names an undo and an unknown capability without breaking', () => {
    const undo: CapabilityChange = {
      id: 9190,
      ts: '2026-12-09T12:00:00+05:30',
      actor: 'owner',
      action: 'capability.revert',
      target: 'picks.sizing@free',
      before: { allowed: true, source: 'plan_map' },
      after: { allowed: null, source: 'default', reason: 'mistake', reverts: 9182 },
    }
    expect(changeText(undo, LIST)).toBe('Undid change 9182: Free: Suggested quantity and ₹ amount back to the normal setting. Why: mistake')
    expect(changeText({ ...CHANGES[1]!, target: 'gone.thing' }, LIST)).toBe('gone.thing switched off for everyone. Why: too many sign-ups')
  })
})

describe('the screen (#335)', () => {
  it('lists every capability with a plain description and a Free and Pro answer', () => {
    const html = view(LIST)
    for (const text of ['Suggested quantity and ₹ amount', "Splits a budget the user types in across today", 'No (normal setting)', 'Yes (set here)', 'Open sign-up']) {
      expect(html).toContain(text)
    }
  })

  it('shows a protected capability as read-only, with no switch offered', () => {
    const html = view({ ...LIST, capabilities: [realOrders] })
    expect(html).toContain('Real orders from My Holdings')
    expect(html).toContain('Protected: changed only in code, with a test and the owner')
    expect(html).not.toContain('Switch off')
  })

  it('says what the owner can do with a switch without overclaiming (#789 N1)', () => {
    const html = view(LIST)
    expect(html).toContain('You can switch it off for everyone or put it back to the normal setting.')
    expect(html).not.toContain('never on')
  })

  it('an everyone-switch offers only "Switch off", never a way to turn it on', () => {
    const html = view({ ...LIST, capabilities: [signup] })
    expect(html).toContain('Switch off')
    expect(html).not.toContain('Switch on')
  })

  it('a switch the server keeps off offers no button at all', () => {
    const html = view({ ...LIST, capabilities: [{ ...signup, deployment: { allowed: false, source: 'default' } }] })
    expect(html).not.toContain('Switch off')
  })

  it('says the owner and testers are not limited by plans', () => {
    expect(view(LIST)).toContain('The owner, and testers while plans are off, can always use everything')
  })

  it('shows the history with an Undo button per change', () => {
    const html = view(LIST, CHANGES)
    expect(html).toContain('Recent changes')
    expect(html).toContain('trial: sizing for Free')
    expect((html.match(/>Undo</g) ?? []).length).toBe(2)
  })

  it('is a tab on the admin screen that uses the two-step call', () => {
    expect(adminSource).toContain("import AdminCapabilities, { firstDetail } from './AdminCapabilities'")
    expect(adminSource).toContain("tab === 'access' && <AdminCapabilities call={moduleCall} onExpired={expired} />")
  })
})

describe('the undo preview shows the access that comes back (#789, #800 before.effective)', () => {
  const grant = (before: Record<string, unknown> | null): CapabilityChange => ({
    ...CHANGES[0]!,
    action: 'capability.plan_map',
    target: 'picks.sizing@free',
    before,
    after: { allowed: true, source: 'plan_map', reason: 'trial' },
  })
  it('an inherited grant with effective: says on or off for the plan', () => {
    expect(undoPreview(grant({ allowed: null, source: 'legacy_plan', effective: false }), LIST)).toBe(
      'Undoing this puts Free: Suggested quantity and ₹ amount back to the normal setting, which is off for Free.',
    )
    const line = changeText(grant({ allowed: null, source: 'legacy_plan', effective: true }), LIST)
    expect(line).toContain('(was on, from the Plans Manager).') // one closing bracket, then the full stop
    expect(line).not.toContain('))')
  })
  it('an older server without effective claims nothing; an explicit earlier grant says on or off', () => {
    expect(undoPreview(grant({ allowed: null, source: 'default' }), LIST)).toContain('back to the normal setting.')
    expect(undoPreview(grant({ allowed: false, source: 'plan_map' }), LIST)).toContain('back off.')
  })
  it('only plan changes have a preview', () => {
    expect(undoPreview(CHANGES[1]!, LIST)).toBeNull()
  })
})
