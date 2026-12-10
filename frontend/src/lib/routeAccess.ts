// A member's plan decides which API routes answer. A route the plan refuses answers 403, so the screen must not
// even ask. This is the ONE place that says, per route, which plan feature opens it. It mirrors ROUTE_RULES in
// backend/src/swing_trade_ml/core/plans.py (a test keeps the two in step); the server still enforces access, so this
// only stops requests that are certain to be refused and never grants anything.
//
// null = no plan feature opens the route: owner only today. When the owner opens one to a plan (backend ROUTE_RULES),
// put the feature key here and the section appears for that plan by itself. After #800 this one function is where
// /me/capabilities replaces the table.

import { useQuery, type QueryKey, type UseQueryOptions } from '@tanstack/react-query'
import { createElement } from 'react'

import { usePlan } from './plan'

export type RouteId =
  | 'candles'
  | 'score_trail'
  | 'score_recipes'
  | 'strategies'
  | 'groww_history'
  | 'market_session'

export const ROUTE_FEATURE: Record<RouteId, string | null> = {
  candles: null, // GET /market-data/candles/{symbol}
  score_trail: null, // GET /ml/score-trail/{symbol}
  score_recipes: null, // GET /ml/score-recipes/{symbol}
  strategies: null, // GET /strategies and /strategies/{id}/signals
  groww_history: null, // GET /groww/history/{symbol}
  market_session: null, // GET /market/session
}

/** Neutral wording for a section the plan does not include. Says nothing about the future. */
export const NOT_IN_PLAN = 'Not included in your plan'

/** True when this person's plan opens the route: everything for the owner (or while plans are off), else the feature. */
export function routeAllowed(
  id: RouteId,
  who: { seesAll: boolean; has: (feature: string) => boolean },
  table: Record<RouteId, string | null> = ROUTE_FEATURE,
): boolean {
  if (who.seesAll) return true
  const feature = table[id]
  return feature != null && who.has(feature)
}

/** Whether to ask for this route. False while the plan is still loading (so nothing is asked early). */
export function useRouteAccess(id: RouteId): { allowed: boolean; loading: boolean } {
  const { plan, seesAll, has, isLoading } = usePlan()
  return { allowed: !!plan && routeAllowed(id, { seesAll, has }), loading: isLoading }
}

/** useQuery that never fires when the plan refuses the route. */
export function useRouteQuery<T>(id: RouteId, options: UseQueryOptions<T, Error, T, QueryKey>) {
  const { allowed } = useRouteAccess(id)
  return useQuery({ ...options, enabled: allowed && (options.enabled ?? true) })
}

export function NotInPlan({ what }: { what?: string }) {
  return createElement('p', { className: 'tm-dim', 'data-testid': 'not-in-plan' }, what ? `${what}: ${NOT_IN_PLAN}` : NOT_IN_PLAN)
}
