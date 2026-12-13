// What the signed-in person may use, read from the server (GET /me/capabilities, the capability registry, #335).
// A screen must not ask for something the plan refuses (it only fails with 403), so each request on the stock page
// is gated on the capability that opens its route. This file keeps NO copy of the access rules: it only names which
// registered capability a route belongs to, and the server's answer decides. The server still enforces every call.
//
// A route that no plan capability opens (the owner's own tools) has no id here: only the owner, or anyone while plans
// are off (`unrestricted`), may ask for it. When the owner opens a route to a plan in the registry, give it that
// capability id below and it appears for those plans by itself. If /me/capabilities is not available (an older
// server) the person's own plan answer from /me/plan decides, so the owner is never locked out.

import { useQuery, type QueryKey, type UseQueryOptions } from '@tanstack/react-query'
import { createElement, type ReactNode } from 'react'

import { api, getToken } from '../api/client'
import { usePlan } from './plan'

export type RouteId =
  | 'candles'
  | 'score_trail'
  | 'score_recipes'
  | 'strategies'
  | 'groww_history'
  | 'market_session'
  | 'brain_score_trail'
  | 'market_snapshot'
  | 'beginner_stock'

/** Registered capability id that opens each route, or null when only the owner may use it. */
export const ROUTE_CAPABILITY: Record<RouteId, string | null> = {
  candles: 'trademind.view', // GET /market-data/candles/{symbol}, opened to TradeMind plans by D25
  score_trail: 'trademind.view', // GET /ml/score-trail/{symbol}, D25. /brain/score-trail stays owner-only
  score_recipes: null,
  strategies: null,
  groww_history: null,
  market_session: null,
  brain_score_trail: null, // GET /brain/score-trail/{symbol}: the Brain's own scores, owner only
  market_snapshot: null, // GET /market-data/snapshot/{symbol}: the live price read, owner only
  beginner_stock: null, // GET /beginner/stock/{symbol}: the plain-words stock brief, owner only
}

/** Neutral wording for a section the plan does not include. Says nothing about the future. */
export const NOT_IN_PLAN = 'Not included in your plan'

export interface MyCapabilities {
  plan: string
  unrestricted: boolean
  previewing: boolean
  capabilities: Record<string, { allowed: boolean; reason?: string | null }>
}

/** The pure answer: may this person ask for a route that `capabilityId` opens (null = owner only)? */
export function capabilityAllowed(caps: MyCapabilities | undefined, capabilityId: string | null, seesAll: boolean): boolean {
  if (!caps) return seesAll // not loaded or not served: the owner (or plans off) may ask, everyone else waits
  if (caps.unrestricted) return true
  return capabilityId != null && caps.capabilities[capabilityId]?.allowed === true
}

export function useMyCapabilities() {
  return useQuery({
    queryKey: ['me-capabilities'],
    queryFn: () => api.myCapabilities(),
    enabled: !!getToken(),
    retry: false,
    staleTime: 60_000,
  })
}

/** Whether to ask for this route. Nothing is asked early: a member waits until the server has answered. */
export function useRouteAccess(id: RouteId): { allowed: boolean; loading: boolean } {
  const { seesAll, isLoading: planLoading } = usePlan()
  const caps = useMyCapabilities()
  return { allowed: capabilityAllowed(caps.data, ROUTE_CAPABILITY[id], seesAll), loading: planLoading || caps.isLoading }
}

/** useQuery that never fires when the plan refuses the route. */
export function useRouteQuery<T>(id: RouteId, options: UseQueryOptions<T, Error, T, QueryKey>) {
  const { allowed } = useRouteAccess(id)
  return useQuery({ ...options, enabled: allowed && (options.enabled ?? true) })
}

export function NotInPlan({ what }: { what?: string }) {
  return createElement('p', { className: 'tm-dim', 'data-testid': 'not-in-plan' }, what ? `${what}: ${NOT_IN_PLAN}` : NOT_IN_PLAN)
}

/** Shows its children when the plan opens the route, else the neutral "Not included in your plan" line. */
export function RouteGate({ id, what, children }: { id: RouteId; what: string; children: ReactNode }) {
  const { allowed } = useRouteAccess(id)
  return allowed ? createElement('div', null, children) : createElement(NotInPlan, { what })
}
