import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactElement } from 'react'
import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import briefApiSource from '../trademind/beginner/api.ts?raw'
import stockPartsSource from '../trademind/stockParts.tsx?raw'
import { GrowwHoldingHistoryCard } from '../trademind/GrowwHoldingHistory'
import { ScoreRecipes } from '../trademind/ScoreRecipes'
import { NOT_IN_PLAN, ROUTE_CAPABILITY, RouteGate, capabilityAllowed, type MyCapabilities, type RouteId } from './capabilities'

const caps = (allowed: string[], unrestricted = false): MyCapabilities => ({
  plan: unrestricted ? 'owner' : 'pro', unrestricted, previewing: false,
  capabilities: Object.fromEntries(['trademind.view', 'picks.view'].map((id) => [id, { allowed: allowed.includes(id), reason: null }])),
})
const plan = (unrestricted = false) => ({
  plan: unrestricted ? 'owner' : 'pro', unrestricted, can_manage_plans: unrestricted, can_see_real_account: false,
  plans_enabled: true, brain_enabled: true, previewing: false, features: [], limits: {},
})
function draw(el: ReactElement, c: MyCapabilities | undefined, unrestricted = false) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  qc.setQueryData(['plan'], plan(unrestricted))
  if (c) qc.setQueryData(['me-capabilities'], c)
  return renderToString(<QueryClientProvider client={qc}>{el}</QueryClientProvider>).replace(/<!-- -->/g, '')
}
const ids = Object.keys(ROUTE_CAPABILITY) as RouteId[]

describe('which routes the server says this person may ask for', () => {
  it('the owner (or plans off) may ask for every route', () => {
    for (const id of ids) expect(capabilityAllowed(caps([], true), ROUTE_CAPABILITY[id], true)).toBe(true)
  })
  it('a member with trademind.view may ask for candles and the score trail, and for no owner-only route', () => {
    for (const id of ids) expect(capabilityAllowed(caps(['trademind.view']), ROUTE_CAPABILITY[id], false)).toBe(ROUTE_CAPABILITY[id] === 'trademind.view')
    expect(capabilityAllowed(caps(['trademind.view']), ROUTE_CAPABILITY.candles, false)).toBe(true)
    expect(capabilityAllowed(caps(['trademind.view']), ROUTE_CAPABILITY.score_trail, false)).toBe(true)
  })
  it('a member without it asks for none of the six', () => {
    for (const id of ids) expect(capabilityAllowed(caps(['picks.view']), ROUTE_CAPABILITY[id], false)).toBe(false)
  })
  it('a member waits until the server has answered; the owner does not', () => {
    expect(capabilityAllowed(undefined, 'trademind.view', false)).toBe(false)
    expect(capabilityAllowed(undefined, 'trademind.view', true)).toBe(true)
  })
  it('a capability the server does not list is not allowed (never guessed)', () => {
    expect(capabilityAllowed(caps(['trademind.view']), 'nope.view', false)).toBe(false)
  })
})

describe('the route gate (D25)', () => {
  const body = <p>section drawn</p>
  it('a member WITH trademind.view sees the price history and the score trail sections', () => {
    for (const id of ['candles', 'score_trail'] as const)
      expect(draw(<RouteGate id={id} what="Section">{body}</RouteGate>, caps(['trademind.view']))).toContain('section drawn')
  })
  it('a member WITHOUT it sees "Not included in your plan" and not the section', () => {
    for (const id of ['candles', 'score_trail'] as const) {
      const h = draw(<RouteGate id={id} what="Section">{body}</RouteGate>, caps([]))
      expect(h).toContain(NOT_IN_PLAN)
      expect(h).not.toContain('section drawn')
    }
  })
  it('the owner always sees them', () => {
    expect(draw(<RouteGate id="candles" what="Section">{body}</RouteGate>, caps([], true), true)).toContain('section drawn')
  })
  it('an older server without /me/capabilities: the owner is not locked out, a member sees the neutral text', () => {
    expect(draw(<RouteGate id="candles" what="Section">{body}</RouteGate>, undefined, true)).toContain('section drawn')
    expect(draw(<RouteGate id="candles" what="Section">{body}</RouteGate>, undefined, false)).toContain(NOT_IN_PLAN)
  })
})

describe('owner-only sections say the neutral text to a member', () => {
  it('score recipes and Groww history', () => {
    expect(draw(<ScoreRecipes symbol="FICTO" />, caps(['trademind.view']))).toContain(NOT_IN_PLAN)
    expect(draw(<GrowwHoldingHistoryCard symbol="FICTO" />, caps(['trademind.view']))).toContain(NOT_IN_PLAN)
  })
  it('wording says nothing about the future', () => {
    expect(NOT_IN_PLAN).toBe('Not included in your plan')
    expect(NOT_IN_PLAN).not.toMatch(/soon|yet|coming|upgrade/i)
  })
})

describe('the market snapshot and the plain-words stock brief are owner-only requests', () => {
  it('no plan capability opens them, so a member (even with trademind.view) asks for neither', () => {
    for (const id of ['market_snapshot', 'beginner_stock'] as const) {
      expect(ROUTE_CAPABILITY[id]).toBeNull()
      expect(capabilityAllowed(caps(['trademind.view']), ROUTE_CAPABILITY[id], false)).toBe(false)
      expect(capabilityAllowed(caps([], true), ROUTE_CAPABILITY[id], true)).toBe(true)
    }
  })
  it('the two requests are gated where they are made', () => {
    expect(stockPartsSource).toContain("useRouteQuery('market_snapshot'")
    expect(briefApiSource).toContain("useRouteAccess('beginner_stock')")
    expect(briefApiSource).toContain('symbol.length > 0 && allowed')
  })
})
