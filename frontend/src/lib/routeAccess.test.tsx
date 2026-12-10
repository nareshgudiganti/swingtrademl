import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactElement } from 'react'
import { renderToString } from 'react-dom/server'
import { afterEach, describe, expect, it } from 'vitest'

import plansSource from '../../../backend/src/swing_trade_ml/core/plans.py?raw'
import { GrowwHoldingHistoryCard } from '../trademind/GrowwHoldingHistory'
import { ScoreRecipes } from '../trademind/ScoreRecipes'
import { NOT_IN_PLAN, ROUTE_FEATURE, routeAllowed, type RouteId } from './routeAccess'

const member = { seesAll: false, has: (f: string) => f === 'trademind' }
const nobody = { seesAll: false, has: () => false }
const owner = { seesAll: true, has: () => false }

const plan = (features: string[], unrestricted = false) => ({
  plan: unrestricted ? 'owner' : 'pro', unrestricted, can_manage_plans: unrestricted, can_see_real_account: false,
  plans_enabled: true, brain_enabled: true, previewing: false, features, limits: {},
})
function draw(el: ReactElement, p: ReturnType<typeof plan>) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  qc.setQueryData(['plan'], p)
  return renderToString(<QueryClientProvider client={qc}>{el}</QueryClientProvider>).replace(/<!-- -->/g, '')
}

const saved = { ...ROUTE_FEATURE }
afterEach(() => Object.assign(ROUTE_FEATURE, saved))

describe('which routes a plan may ask for', () => {
  it('the owner (or plans off) may ask for every route', () => {
    for (const id of Object.keys(ROUTE_FEATURE) as RouteId[]) expect(routeAllowed(id, owner)).toBe(true)
  })
  it('a member asks for none of the owner-only routes, whatever features the plan has', () => {
    for (const id of Object.keys(ROUTE_FEATURE) as RouteId[]) {
      expect(routeAllowed(id, member)).toBe(false)
      expect(routeAllowed(id, nobody)).toBe(false)
    }
  })
  it('once a route is opened to a feature, exactly the plans with it may ask', () => {
    const table = { ...ROUTE_FEATURE, candles: 'trademind' }
    expect(routeAllowed('candles', member, table)).toBe(true)
    expect(routeAllowed('candles', nobody, table)).toBe(false)
    expect(routeAllowed('score_trail', member, table)).toBe(false)
  })
  it('stays in step with ROUTE_RULES on the server: a route is null here exactly when no plan rule lists it', () => {
    const prefix: Record<RouteId, string> = {
      candles: '/market-data/candles', score_trail: '/ml/score-trail', score_recipes: '/ml/score-recipes',
      strategies: '/strategies', groww_history: '/groww/history', market_session: '/market/session',
    }
    const rules = plansSource.slice(plansSource.indexOf('ROUTE_RULES: dict'), plansSource.indexOf('def brain_route_access'))
    for (const id of Object.keys(prefix) as RouteId[]) {
      const listed = rules.includes(`("GET", "${prefix[id]}`)
      expect(listed, `${id}: server rule listed = ${listed}, table = ${ROUTE_FEATURE[id]}`).toBe(ROUTE_FEATURE[id] != null)
    }
  })
})

describe('a section the plan does not include', () => {
  it('says "Not included in your plan" for a member (score recipes, Groww history)', () => {
    expect(draw(<ScoreRecipes symbol="FICTO" />, plan(['trademind']))).toContain(NOT_IN_PLAN)
    expect(draw(<GrowwHoldingHistoryCard symbol="FICTO" />, plan(['trademind']))).toContain(NOT_IN_PLAN)
  })
  it('says nothing about the future', () => {
    expect(NOT_IN_PLAN).toBe('Not included in your plan')
    expect(NOT_IN_PLAN).not.toMatch(/soon|yet|coming|upgrade/i)
  })
  it('with the capability granted (mocked) the section is no longer blocked', () => {
    ROUTE_FEATURE.score_recipes = 'trademind'
    ROUTE_FEATURE.groww_history = 'trademind'
    expect(draw(<ScoreRecipes symbol="FICTO" />, plan(['trademind']))).not.toContain(NOT_IN_PLAN)
    expect(draw(<GrowwHoldingHistoryCard symbol="FICTO" />, plan(['trademind']))).not.toContain(NOT_IN_PLAN)
  })
  it('the owner is never blocked', () => {
    expect(draw(<ScoreRecipes symbol="FICTO" />, plan([], true))).not.toContain(NOT_IN_PLAN)
  })
})
