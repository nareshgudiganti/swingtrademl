import { useQuery } from '@tanstack/react-query'

import { BASE_URL, getPreviewPlan, getToken } from '../../api/client'
import { useRouteAccess } from '../../lib/capabilities'
import type { EventItem, EvidenceSummary, InsightsData, InsightsPeriod, StockBriefData } from './types'

/** Read-only GET. Same headers as client.ts's private authHeaders (which client.ts does not export). */
async function getJson<T>(path: string): Promise<T> {
  const token = getToken()
  const preview = getPreviewPlan()
  const response = await fetch(`${BASE_URL}${path}`, {
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(preview ? { 'X-Preview-Plan': preview } : {}),
    },
  })
  if (!response.ok) {
    let detail = response.statusText
    try {
      const body = await response.json()
      detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail)
    } catch {
      /* keep statusText */
    }
    throw new Error(detail)
  }
  return response.json() as Promise<T>
}

export function useStockBrief(symbol: string) {
  // The plain-words brief is not in any plan's capabilities: a plan account does not ask for it (it would answer 403).
  const { allowed } = useRouteAccess('beginner_stock')
  return useQuery({
    queryKey: ['beginner', 'stock', symbol],
    queryFn: () => getJson<StockBriefData>(`/beginner/stock/${encodeURIComponent(symbol)}`),
    enabled: symbol.length > 0 && allowed,
  })
}

export function useUpcomingEvents(scope: 'watchlist' | 'held' | 'all', symbol?: string) {
  const q = symbol ? `?symbol=${encodeURIComponent(symbol)}` : `?scope=${scope}`
  return useQuery({
    queryKey: ['beginner', 'events', scope, symbol ?? null],
    queryFn: () => getJson<EventItem[]>(`/beginner/events${q}`),
  })
}

export function useEvidence() {
  return useQuery({
    queryKey: ['beginner', 'evidence'],
    queryFn: () => getJson<EvidenceSummary>('/beginner/evidence'),
  })
}

export function useInsights(period: InsightsPeriod) {
  return useQuery({
    queryKey: ['beginner', 'insights', period],
    queryFn: () => getJson<InsightsData>(`/beginner/insights?period=${period}`),
  })
}

/** One 5-day similar-case evidence record per idea of a run (backend services/similar_case_evidence.py). Counts
 *  only: never a rate or a chance of success. One request per run, shared by every card of that run. */
export type SimilarCasesItem = {
  horizon_days: number
  recorded: boolean
  status: 'enough_cases' | 'insufficient' | 'not_recorded'
  headline: string
  min_cases: number
  model: { name: string | null; version: string | null; note: string }
  historical: {
    similar_cases: number | null
    situation: string | null
    widened: string[]
    stock_graded_days: number
    stock_evidence_range: { from: string | null; to: string | null }
  }
  forward: { finished_records: number; ended: Record<string, number>; range: { from: string | null; to: string | null } }
}
export type SimilarCases = { run_id: string; horizon_days: number; min_cases: number; items: Record<string, SimilarCasesItem> }

export function useSimilarCases(runId: string | undefined) {
  return useQuery({
    queryKey: ['beginner', 'similar-cases', runId],
    queryFn: () => getJson<SimilarCases>(`/brain/runs/${encodeURIComponent(runId!)}/similar-cases`),
    enabled: !!runId,
    retry: false,
    staleTime: 5 * 60_000,
  })
}
