// One market-context record for every screen that shows the market: the run's stored mode and reason, and the key
// inputs as read for that run (backend services/market_context.py, GET /brain/runs/{id}/market). Display only.
// Nothing here falls back to today's live read (/market-data/regime): a missing input says "not available".

import { useQuery } from '@tanstack/react-query'

import { api } from '../api/client'
import type { BrainRun, MarketContext } from '../api/types'
import { inr } from './ui'

export function useMarketContext(run: BrainRun | undefined) {
  return useQuery({
    queryKey: ['brainRunMarket', run?.run_id],
    queryFn: () => api.brainRunMarket(run!.run_id),
    enabled: !!run?.run_id,
    retry: false,
    staleTime: 5 * 60_000,
  })
}

export const NOT_AVAILABLE = 'not available'

/** The trend in the words the market screens already use ("bullish" / "bearish"); anything else is unknown. */
export function trendRegime(ctx: MarketContext | undefined): 'bullish' | 'bearish' | 'unknown' {
  const t = ctx?.inputs.trend
  return t === 'up' ? 'bullish' : t === 'down' ? 'bearish' : 'unknown'
}

/** What the mode was judged on, one plain line each. A missing input says so. */
export function inputLines(ctx: MarketContext): { key: string; label: string; text: string }[] {
  const i = ctx.inputs
  const pct = (v: number | null) => (v == null ? NOT_AVAILABLE : `${Math.round(v * 100)}% of stocks above their 50-day average`)
  const crore = (v: number | null) =>
    v == null ? NOT_AVAILABLE : `${v < 0 ? 'sold' : 'bought'} ₹${inr(Math.abs(v), 0)} crore net over the last 5 days`
  return [
    { key: 'breadth', label: 'Market breadth', text: pct(i.breadth_pct) },
    { key: 'fii', label: 'Foreign investors (FII)', text: crore(i.fii_net_5d_cr) },
    { key: 'vix', label: 'Fear level (India VIX)', text: i.vix == null ? NOT_AVAILABLE : i.vix.toFixed(1) },
  ]
}
