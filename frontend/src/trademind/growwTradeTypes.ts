// #687 Trade Activity and report backfill: shapes of GET /groww/trades and POST /groww/import/{preview,apply}.
// Lives apart from api/types.ts so the Groww Tracker tabs stay in their own files.

export type TradeLinkState = 'linked' | 'unlinked' | 'unresolved'

export interface GrowwTrade {
  stock: string
  /** IST ISO time, or null when the report gave only a date. */
  traded_at: string | null
  trade_date: string
  side: 'BUY' | 'SELL'
  quantity: number
  price: number
  /** api = captured live from Groww, import = backfilled from a report. */
  source: 'api' | 'import'
  /** Buys only: the advice that was out before the trade; null for sells. */
  link: {
    state: TradeLinkState
    reason: string | null
    text: string | null
    /** #697: the linked idea was a research experiment. */
    research_experiment?: boolean
    research_label?: string | null
  } | null
}

export type ImportRowState = 'new' | 'already_present' | 'unresolved' | 'invalid'

export interface ImportRow {
  row: number
  state: ImportRowState
  reason: string | null
  reason_text: string | null
  symbol: string | null
  side: string | null
  quantity: number | null
  price: number | null
  traded_at: string | null
  trade_date: string | null
}

export interface ImportBuyDate {
  symbol: string
  state: 'set' | 'incomplete' | 'already_known'
  date: string | null
}

export interface ImportResult {
  token: string
  total: number
  counts: Record<ImportRowState, number>
  rows: ImportRow[]
  rows_truncated: boolean
  links: { linked: number; unlinked: number; unresolved: number }
  buy_dates: ImportBuyDate[]
  batch_id: number | null
}
