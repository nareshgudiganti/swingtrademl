// Thin fetch wrapper around the FastAPI backend.

import type {
  AlertHealth,
  BlockedIdeasSummary,
  BillingCheckout,
  BillingMe,
  BillingPlans,
  BillingSubscription,
  ExperimentOutcome,
  HealthBook,
  HoldingsHealth,
  ExperimentPickIn,
  ExperimentReport,
  ExperimentSelection,
  IdeaReport,
  IdeaReportQuery,
  ObsDays,
  ObsForwardGate,
  ObsScoreBands,
  ObsLearning,
  ObsOutcomes,
  ObsClaim,
  ObsRunDetail,
  ObsRuns,
  ObsStockDetail,
  ObsStocks,
  RealAccount,
  RealOrder,
  RealOrdersStatus,
  BrainAlertPreview,
  BrainAlertRecord,
  BrainAlertSend,
  BrainApproval,
  ModelApprovalBody,
  BrainCompare,
  BrainDecision,
  BrainEpisode,
  BrainLearning,
  BrainProposal,
  BrainStage,
  BrainStageName,
  BrainTrack,
  BrainWhatIf,
  BrainHealth,
  BrainModules,
  BrainRun,
  BrainRunQueued,
  MarketSession,
  TradingRulesDto,
  BrainRunSummary,
  BrainTraceEvent,
  BrainWhy,
  Candle,
  CompanyResearchSample,
  CompanyView,
  CompareView,
  ShadowTestView,
  PriceSnapshot,
  CurrentUser,
  AdminUser,
  MyPlan,
  PlanCatalogue,
  RegistrySlot,
  RegistrySlotChange,
  RegistrySlots,
  LanePicks,
  LanePickRow,
  HorizonReport,
  LanesResponse,
  PlanConfig,
  PlanPick,
  TopPick,
  DetailedPosition,
  StockScoreTrail,
  StockScoreRecipes,
  BrainScoreTrail,
  EquityPoint,
  FinanceCalculationSummary,
  FinanceCategorySummary,
  FinanceCustomRule,
  FinanceFilters,
  FinanceIngestedFile,
  FinanceIngestResult,
  FinanceLoan,
  FinanceMerchantSummary,
  FinanceMonthlyCategorySummary,
  FinanceMonthlySummary,
  FinanceNetWorth,
  FinanceRecategorizeResult,
  FinanceRuleUpsertResult,
  FinanceTransaction,
  BuyListRow,
  FinanceDailyCategory,
  FinanceRecurringBill,
  Holding,
  Instrument,
  MyWatchlist,
  SavedIdeaOutcomes,
  MyWatchlistItem,
  WatchlistHit,
  SoldRecord,
  WatchTracker,
  GrowwMatching,
  GrowwReconcile,
  GrowwHoldingHistory,
  GrowwReport,
  GrowwStatus,
  GrowwSyncResult,
  KiteLoginResponse,
  HorizonAccuracy,
  MarketContext,
  MarketRegime,
  MlThresholds,
  MLModel,
  CalibrationReport,
  CurrentLimits,
  MessageResponse,
  RiskEvent,
  SystemState,
  MutualFundHolding,
  MutualFundSearchResult,
  PortfolioSummary,
  Prediction,
  PredictionRun,
  RealReport,
  ScanResult,
  Strategy,
  StrategyPerformanceResponse,
  StrategySignal,
  StrategyType,
  SystemStatus,
  Trade,
  TrackRecordSignal,
} from './types'
import {
  collectionPath as intelCollectionPath,
  detailPath as intelDetailPath,
  type IntelHorizon,
  type StockIntelligenceCollection,
  type StockIntelligenceDetail,
  type StockIntelligenceQuery,
  type StockIntelligenceResolve,
} from './stockIntelligence'
import type { MyCapabilities } from '../lib/capabilities'
import type { AlertSettings, AlertSettingsUpdate } from '../trademind/alerts'
import type { AdminJobs, FeedRevisions, IngestStatus, ScanSummary } from '../trademind/jobs'
import type { AuthOptions, InviteForm } from '../auth/authRules'
import type { DeletionStatus } from '../lib/deletionRules'
import type { InviteDecision, InviteRequestRow } from '../trademind/invites'
import type { BrainChanges } from '../trademind/changes'
import type { SavedScreen, SavedScreens, ScreenDigest, ScreenSpec } from '../trademind/savedScreens'
import type { RealTaxExport } from '../trademind/taxRecords'
import type { EvidenceIndex } from '../trademind/evidenceIndex'
import type { ExplainerAnswer } from '../trademind/explainerTypes'
import type { ResearchJournal } from '../trademind/researchJournal'
import type { ValidationRuns } from '../trademind/validationRuns'
import type { EvidenceReportData } from '../trademind/evidenceReport'
import type { EvidenceTimelineData } from '../trademind/evidenceTimeline'
import type { PaperFillTrace, PaperPortfolioDetail, PaperRunSummary, PaperRuns } from '../trademind/paperObservatory'
import type { PaperReport } from '../trademind/paperReport'
import type { ForwardCheck, ForwardDay, ForwardDays, ForwardReview, ForwardRuns, ForwardToday } from '../trademind/paperForward'
import type { PositionHistory, PositionList } from '../trademind/paperForwardPositions'
import type { GrowwTrade, ImportResult } from '../trademind/growwTradeTypes'

export const BASE_URL = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000/api/v1'

// The dashboard authenticates as a real user: POST /auth/login or /auth/signup
// returns a JWT, which is what every subsequent request carries as a bearer
// token. (The backend also accepts a shared X-API-Key as an alternative, but
// that path exists for scripts/automation — the dashboard never uses it.)
const TOKEN_STORAGE = 'stml.token'

export function getToken(): string {
  return localStorage.getItem(TOKEN_STORAGE) ?? ''
}

export function setToken(token: string): void {
  localStorage.setItem(TOKEN_STORAGE, token.trim())
}

export function clearToken(): void {
  localStorage.removeItem(TOKEN_STORAGE)
}

// The owner can view the app exactly as a Free / Plus / Pro user sees it.
// The chosen plan rides on every request as X-Preview-Plan; the backend only
// honours it for the owner. Storage can throw (private mode), so every
// access is guarded and "no preview" is the safe fallback.
const PREVIEW_STORAGE = 'stml.previewPlan'

export function getPreviewPlan(): string {
  try {
    return localStorage.getItem(PREVIEW_STORAGE) ?? ''
  } catch {
    return ''
  }
}

export function setPreviewPlan(plan: string | null): void {
  try {
    if (plan) localStorage.setItem(PREVIEW_STORAGE, plan)
    else localStorage.removeItem(PREVIEW_STORAGE)
  } catch {
    /* the preview just won't persist */
  }
}

function authHeaders(token: string): Record<string, string> {
  const preview = getPreviewPlan()
  return {
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...(preview ? { 'X-Preview-Plan': preview } : {}),
  }
}

/**
 * Google sign-in comes back with `?login_code=...` (one use, 60 seconds).
 * Read it and strip it from the address bar before anything renders. An old
 * `?token=` link is stripped and never honoured, EXCEPT on the two email-link pages
 * (/verify-email and /reset-password): there `?token=` is the one-time link from the email
 * and those pages read it themselves, then take it out of the address bar.
 */
export const EMAIL_LINK_PATHS = ['/verify-email', '/reset-password', '/confirm-deletion', '/cancel-deletion']

export function takeLoginCodeFromRedirect(): string | null {
  const url = new URL(window.location.href)
  const path = url.pathname.replace(/\/+$/, '')
  const keepToken = EMAIL_LINK_PATHS.includes(path)
  if (!url.searchParams.has('login_code') && !(url.searchParams.has('token') && !keepToken)) return null
  const code = url.searchParams.get('login_code')
  url.searchParams.delete('login_code')
  if (!keepToken) url.searchParams.delete('token')
  window.history.replaceState({}, '', url.toString())
  return code
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code: string | null = null,
  ) {
    super(message)
    this.name = 'ApiError'
  }
}

/** Two-step code for the privileged /admin/* calls. Lives in memory only (it expires after 15 minutes). */
let adminStepUp = ''
export function setAdminStepUp(token: string): void {
  adminStepUp = token
}
export type StepUpKind = 'verify' | 'enrol'
type StepUpHandler = (kind: StepUpKind) => Promise<string | null>
let stepUpHandler: StepUpHandler | null = null
/** The app registers one prompt; request() uses it when the server asks for the admin's two-step code. */
export function registerStepUpHandler(handler: StepUpHandler | null): void {
  stepUpHandler = handler
}

/** `anonymous` sends no credentials at all, so a 401 can never clear a stored token. */
async function request<T>(path: string, init?: RequestInit, anonymous = false, retried = false): Promise<T> {
  const token = anonymous ? '' : getToken()
  const isAdminPath = path.startsWith('/admin/')
  const response = await fetch(`${BASE_URL}${path}`, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...(anonymous ? {} : authHeaders(token)),
      ...(isAdminPath && adminStepUp ? { 'X-Admin-Mfa': adminStepUp } : {}),
      ...init?.headers,
    },
  })

  if (!response.ok) {
    // A 401 on an authenticated request means the token expired or was
    // revoked — drop it so the app falls back to the login screen instead of
    // looping on the same failing request.
    if (response.status === 401 && token) {
      clearToken()
    }

    // FastAPI returns {detail: ...}; fall back to the status line when the
    // body is empty or not JSON (a proxy error page, for instance).
    let detail = response.statusText
    let code: string | null = null
    try {
      const body = await response.json()
      if (typeof body.detail === 'string') {
        detail = body.detail
      } else if (body.detail && typeof body.detail.message === 'string') {
        detail = body.detail.message
        code = typeof body.detail.code === 'string' ? body.detail.code : null
      } else {
        detail = JSON.stringify(body.detail)
      }
    } catch {
      /* keep statusText */
    }
    // The server wants the admin's two-step code: ask once, then repeat the same call.
    if (
      response.status === 403 &&
      isAdminPath &&
      !retried &&
      stepUpHandler &&
      (code === 'mfa_required' || code === 'mfa_setup_required')
    ) {
      adminStepUp = ''
      const fresh = await stepUpHandler(code === 'mfa_setup_required' ? 'enrol' : 'verify')
      if (fresh) {
        adminStepUp = fresh
        return request<T>(path, init, anonymous, true)
      }
    }
    throw new ApiError(detail, response.status, code)
  }

  if (response.status === 204) return undefined as T
  return response.json() as Promise<T>
}

/** Same as request<T>() but for multipart bodies (file uploads) — must NOT
 * set Content-Type itself, so the browser attaches the multipart boundary. */
async function requestForm<T>(path: string, form: FormData): Promise<T> {
  const token = getToken()
  const response = await fetch(`${BASE_URL}${path}`, {
    method: 'POST',
    body: form,
    headers: authHeaders(token),
  })

  if (!response.ok) {
    if (response.status === 401 && token) {
      clearToken()
    }
    let detail = response.statusText
    try {
      const body = await response.json()
      detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail)
    } catch {
      /* keep statusText */
    }
    throw new ApiError(detail, response.status)
  }

  return response.json() as Promise<T>
}

/** A GET whose answer is a file (CSV), not JSON. Same credentials and errors as request<T>(). */
async function requestFile(path: string): Promise<Response> {
  const token = getToken()
  const response = await fetch(`${BASE_URL}${path}`, { headers: authHeaders(token) })
  if (!response.ok) {
    if (response.status === 401 && token) clearToken()
    let detail = response.statusText
    try {
      const body = await response.json()
      detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail)
    } catch {
      /* keep statusText */
    }
    throw new ApiError(detail, response.status)
  }
  return response
}

async function requestText(path: string): Promise<string> {
  return (await requestFile(path)).text()
}

/** The file exactly as the server sent it (byte for byte), for a download. Reading it as text would drop the
 *  byte-order mark that spreadsheet programs use to open the file with the right accents and symbols. */
async function requestBlob(path: string): Promise<Blob> {
  return (await requestFile(path)).blob()
}

/** Builds a `?a=1&b=2` suffix from a params object, dropping empty/undefined
 * values — shared by every filterable finance endpoint. Takes `object` rather
 * than `Record<string, ...>` so callers can pass a plain interface (e.g.
 * `FinanceFilters`) without hitting Record's index-signature requirement. */
function qs(params: object): string {
  const entries = Object.entries(params as Record<string, string | number | undefined>).filter(
    ([, v]) => v !== undefined && v !== '',
  ) as [string, string | number][]
  if (!entries.length) return ''
  const search = new URLSearchParams(entries.map(([k, v]) => [k, String(v)]))
  return `?${search.toString()}`
}

const get = <T>(path: string) => request<T>(path)
const post = <T>(path: string, body?: unknown) =>
  request<T>(path, { method: 'POST', body: body ? JSON.stringify(body) : undefined })
/** A POST that carries no sign-in: for calls made before there is a session. */
const postPublic = <T>(path: string, body?: unknown) =>
  request<T>(path, { method: 'POST', body: body ? JSON.stringify(body) : undefined }, true)
const patch = <T>(path: string, body: unknown) =>
  request<T>(path, { method: 'PATCH', body: JSON.stringify(body) })
const put = <T>(path: string, body: unknown) =>
  request<T>(path, { method: 'PUT', body: JSON.stringify(body) })
const del = <T>(path: string) => request<T>(path, { method: 'DELETE' })

/** Full-page navigation, not a fetch: Google's consent screen must be a real
 * browser redirect, and the backend replies with one too. */
export function googleLoginUrl(): string {
  return `${BASE_URL}/auth/google/login`
}

export const api = {
  // ------------------------------------------------------------- system --
  status: () => get<SystemStatus>('/status'),
  refreshData: () => post<SystemStatus>('/refresh-data'),

  // -------------------------------------------------------------- auth --
  login: (username: string, password: string) =>
    post<{ access_token: string }>('/auth/login', { username, password }),
  // The code only works with the sign-in cookie the server set in this browser
  // (issue #373); `include` so it is also sent when the API is on another port (local dev).
  exchangeLoginCode: (code: string) =>
    request<{ access_token: string }>(
      '/auth/google/exchange',
      { method: 'POST', body: JSON.stringify({ code }), credentials: 'include' },
      true,
    ),
  changePassword: (current_password: string, new_password: string) =>
    post<{ access_token: string }>('/auth/password', { current_password, new_password }),
  logoutEverywhere: () => post<{ message: string }>('/auth/logout-all'),
  signup: (username: string, password: string, email?: string, inviteCode?: string) =>
    postPublic<{ access_token: string }>('/auth/signup', {
      username,
      password,
      email,
      ...(inviteCode ? { invite_code: inviteCode } : {}),
    }),
  authOptions: () => get<AuthOptions>('/auth/options'),
  // Open sign-up: never returns a token (the same answer for a new and an existing email). Sign in afterwards.
  register: (body: { full_name: string; email: string; password: string; mobile?: string }) =>
    postPublic<{ message: string }>('/auth/register', body),
  verifyEmail: (token: string) => postPublic<{ message: string }>('/auth/verify-email', { token }),
  resendVerification: (email: string) => postPublic<{ message: string }>('/auth/resend-verification', { email }),
  forgotPassword: (email: string) => postPublic<{ message: string }>('/auth/forgot-password', { email }),
  resetPassword: (token: string, new_password: string) =>
    postPublic<{ message: string }>('/auth/reset-password', { token, new_password }),
  // ----------------------------------------------------------- billing --
  billingPlans: () => get<BillingPlans>('/billing/plans'),
  billingMe: () => get<BillingMe>('/billing/me'),
  billingCheckout: () => post<BillingCheckout>('/billing/checkout'),
  billingCancel: (atCycleEnd = true) => post<{ subscription: BillingSubscription | null }>('/billing/cancel', { at_cycle_end: atCycleEnd }),
  billingFakePay: (subscriptionId: string) =>
    post<{ subscription: BillingSubscription | null }>('/billing/fake/simulate', { event: 'activated', subscription_id: subscriptionId }),
  // ------------------------------------------------- account deletion --
  deletionStatus: () => get<DeletionStatus>('/account/deletion'),
  requestDeletion: (password: string | null) =>
    post<{ message: string }>('/account/deletion/request', { password: password || null }),
  confirmDeletion: (token: string) =>
    postPublic<{ message: string; scheduled_for: string }>('/account/deletion/confirm', { token }),
  keepAccount: (token: string) => postPublic<{ message: string }>('/account/deletion/cancel', { token }),
  exportMyData: () => get<Record<string, unknown>>('/account/export'),
  requestInvite: (body: InviteForm) => {
    const phone = body.phone.trim()
    return postPublic<{ message: string }>('/auth/invite-request', { ...body, phone: phone || null })
  },
  me: () => get<CurrentUser>('/auth/me'),
  kiteLogin: () => get<KiteLoginResponse>('/auth/kite/login'),

  // -------------------------------------------------------------- plans --
  myPlan: () => get<MyPlan>('/me/plan'),
  // The owner's explainer (TM-064). The question travels in the body, never in the address.
  askExplainer: (question: string) => post<ExplainerAnswer>('/assistant/ask', { question }),
  explainerFeedback: (helpful: boolean) => post<{ counted: boolean }>('/assistant/feedback', { helpful }),
  myCapabilities: () => get<MyCapabilities>('/me/capabilities'),
  planSwitch: () => get<{ enabled: boolean }>('/admin/switch'),
  setPlanSwitch: (enabled: boolean) => put<{ enabled: boolean }>('/admin/switch', { enabled }),
  planCatalogue: () => get<PlanCatalogue>('/admin/features'),
  // Model registry (phase 1, owner only): reads, plus one write that changes a slot's research notes.
  modelRegistrySlots: () => get<RegistrySlots>('/model-registry/slots'),
  modelRegistryChange: (slotKey: string, body: RegistrySlotChange) =>
    patch<RegistrySlot>(`/model-registry/slots/${encodeURIComponent(slotKey)}`, body),
  lanePicks: (horizon?: number, cap?: string, from?: string, to?: string) => {
    const q = new URLSearchParams()
    if (horizon) q.set('horizon', String(horizon))
    if (cap) q.set('cap', cap)
    if (from) q.set('from', from)
    if (to) q.set('to', to)
    const qs = q.toString()
    return get<LanePicks>(`/research/lane-picks${qs ? `?${qs}` : ''}`)
  },
  lanes: () => get<LanesResponse>('/research/lanes'),
  horizonReport: () => get<HorizonReport>('/research/lanes/horizon-report'),
  lanePickRows: (slotKey: string, limit = 100) =>
    get<LanePickRow[]>(`/research/lanes/${encodeURIComponent(slotKey)}/picks?limit=${limit}`),
  h05Report: () => get<{ runs: unknown[]; verdict?: { state?: string } }>('/research/h05/report'),
  plans: () => get<PlanConfig[]>('/admin/plans'),
  savePlan: (key: string, body: Pick<PlanConfig, 'features' | 'limits'>) =>
    put<PlanConfig>(`/admin/plans/${key}`, body),
  users: () => get<AdminUser[]>('/admin/users'),
  setUserPlan: (userId: number, plan: string) => put<AdminUser>(`/admin/users/${userId}/plan`, { plan }),

  // ---------------------------------------- scheduled jobs (owner, read-only) --
  adminJobs: () => get<AdminJobs>('/admin/jobs'),
  adminFeedRevisions: () => get<FeedRevisions>('/admin/jobs/feed-revisions'),
  adminIngest: () => get<IngestStatus>('/admin/jobs/ingest'),
  adminScanSummary: () => get<ScanSummary>('/admin/jobs/scan'),
  // Urgent Telegram alerts that did not get through (#516; owner, read-only).
  adminAlertHealth: () => get<AlertHealth>('/admin/alert-health'),

  // ------------------------------------------- invites (signed-in owner only) --
  adminInvites: () => get<InviteRequestRow[]>('/admin/invites'),
  approveInvite: (id: number, note?: string) =>
    post<InviteDecision>(`/admin/invites/${id}/approve`, { note: note || null }),
  rejectInvite: (id: number, note?: string) =>
    post<InviteRequestRow>(`/admin/invites/${id}/reject`, { note: note || null }),
  newInviteCode: (id: number) => post<InviteDecision>(`/admin/invites/${id}/new-code`, {}),

  // ---------------------------------------------------------- portfolio --
  // Everything below asks for `book=bot`: the bot's own book, in whichever
  // mode the bot is running (paper rows while in paper, real ones once
  // live). It deliberately excludes the shares bought by hand in Zerodha —
  // those are the My Holdings book, and they are stored as mode="live"
  // whatever the bot is doing, so a mode filter alone would merge the two
  // the day we switch to live.
  summary: (mode?: string) =>
    get<PortfolioSummary>(`/portfolio/summary?book=bot${mode ? `&mode=${mode}` : ''}`),
  positions: () => get<DetailedPosition[]>('/portfolio/positions/detailed?book=bot'),
  // Both books at once, for the Strategies tab's per-strategy "held right
  // now" count — `real_trading` is a strategy in that list too, so counting
  // only the bot's book would report it as holding nothing once we're live.
  positionsAllBooks: () => get<DetailedPosition[]>('/portfolio/positions/detailed?book=all'),
  // The My Holdings book — shares bought by hand in Zerodha, tracked under
  // the advisory "real_trading" strategy with the same confidence/stop-loss
  // fields, but never traded by the bot.
  realPositions: () => get<DetailedPosition[]>('/portfolio/positions/detailed?book=real'),
  // Read-only health check of ONE book's holdings (never "all": paper and real are never added together).
  // book=real is refused by the server for anyone not in REAL_ACCOUNT_USERS.
  holdingsHealth: (book: HealthBook) => get<HoldingsHealth>(`/portfolio/health?book=${book}`),
  // strategyId is optional: the backend creates or reuses the advisory
  // `real_trading` strategy when it's omitted, so a fresh install doesn't
  // need one hand-built first.
  importRealHoldings: (strategyId?: number) =>
    post<
      {
        symbol: string
        status: string
        reason?: string
        quantity?: number
        entry_price?: number
        current_price?: number
        stop_loss?: number | null
        take_profit?: number | null
        levels_basis?: string
      }[]
    >(
      strategyId == null
        ? '/portfolio/positions/import-holdings'
        : `/portfolio/positions/import-holdings?strategy_id=${strategyId}`,
    ),
  holdings: () => get<Holding[]>('/portfolio/holdings'),
  closePosition: (id: number, reason = 'MANUAL') =>
    post<MessageResponse>(`/portfolio/positions/${id}/close`, { reason }),
  // Real positions have no broker order to auto-close against — this
  // records the sale you already made yourself in Zerodha, at the price you
  // actually got, rather than closePosition() above (which would place a
  // real/paper order through whichever broker the app is currently in).
  manualClosePosition: (id: number, exitPrice: number) =>
    post<Trade>(`/portfolio/positions/${id}/manual-close`, { exit_price: exitPrice }),
  // REAL orders to Zerodha for My Holdings — owner only, refused by the
  // server unless the real-orders switch is on and the limits allow it.
  // Whole Zerodha account at a glance — live, read-only.
  realAccount: () => get<RealAccount>('/portfolio/real/account'),
  realOrdersStatus: () => get<RealOrdersStatus>('/portfolio/real/orders-status'),
  realQuote: (symbol: string) =>
    get<{ symbol: string; exchange: string; price: number }>(
      `/portfolio/real/quote?symbol=${encodeURIComponent(symbol)}`,
    ),
  realBuy: (symbol: string, quantity: number) =>
    post<RealOrder>('/portfolio/real/buy', { symbol, quantity }),
  realSell: (id: number, quantity?: number) =>
    post<RealOrder>(`/portfolio/real/positions/${id}/sell`, quantity ? { quantity } : {}),
  trades: (limit = 100) => get<Trade[]>(`/portfolio/trades?limit=${limit}&book=bot`),
  // features 6 + 7: closed paper trades by period, and the same rows as a spreadsheet file
  paperReport: (period: string, params: Record<string, string | number>) =>
    get<PaperReport>(`/portfolio/paper-report${qs({ period, ...params })}`),
  paperReportCsv: (params: Record<string, string | number>) => requestBlob(`/portfolio/paper-report.csv${qs(params)}`),
  // Every sale recorded in the owner's real book (My Holdings), all time. Refused by the server for non-owners.
  realTrades: (limit = 1000) => get<Trade[]>(`/portfolio/trades?limit=${limit}&book=real&all_time=true`),
  testerSummary: () => get<PortfolioSummary>('/portfolio/summary?book=tester'),
  realSummary: () => get<PortfolioSummary>('/portfolio/summary?book=real'),
  testerPositions: () => get<DetailedPosition[]>('/portfolio/positions/detailed?book=tester'),
  testerTrades: (limit = 500) => get<Trade[]>(`/portfolio/trades?limit=${limit}&book=tester&all_time=true`),
  testerPaperBuy: (body: { symbol: string; quantity: number; cap_tier: string; exchange?: string }) =>
    post<{ position_id: number; symbol: string; quantity: number; entry_price: number; cap_tier: string }>(
      '/portfolio/tester/buy',
      body,
    ),
  capitalAdded: () =>
    get<{ starting_capital: number; added: { at: string; amount: number }[]; total_added: number }>(
      '/portfolio/capital-added',
    ),
  addCapital: (amount: number, note?: string) =>
    post<{ added: number; at: string; account_value: number; cash: number }>('/portfolio/capital-added', {
      amount,
      note,
    }),
  equityCurve: (days = 180) => get<EquityPoint[]>(`/portfolio/equity-curve?days=${days}`),

  // ------------------------------------------------------------ signals --
  buyList: () => get<BuyListRow[]>('/signals/buy-list'),
  // Today's picks, already cut to what the signed-in person's plan shows.
  picks: () => get<PlanPick[]>('/signals/picks'),
  topPicks: (budget: number) => get<TopPick[]>(`/signals/top-picks?budget=${budget}`),
  scanResults: () => get<TrackRecordSignal[]>('/signals/track-record'),

  // --------------------------------------------------------- strategies --
  strategies: () => get<Strategy[]>('/strategies'),
  strategyTypes: () => get<StrategyType[]>('/strategies/types'),
  createStrategy: (body: Partial<Strategy>) => post<Strategy>('/strategies', body),
  deleteStrategy: (id: number) => del<MessageResponse>(`/strategies/${id}`),
  activateStrategy: (id: number) => post<Strategy>(`/strategies/${id}/activate`),
  deactivateStrategy: (id: number) => post<Strategy>(`/strategies/${id}/deactivate`),
  scanAll: () => post<ScanResult>('/strategies/scan-all'),
  strategyPerformance: () => get<StrategyPerformanceResponse>('/strategies/performance'),
  // Every signal type (including HOLD), symbol-resolved, newest first. A
  // strategy's most recent scan always sorts to the top `limit` rows, since
  // each scan writes a fresh batch strictly after the previous one.
  strategySignals: (id: number, limit = 100) =>
    get<StrategySignal[]>(`/strategies/${id}/signals?limit=${limit}`),

  // ---------------------------------------------------------------- ml --
  models: () => get<MLModel[]>('/ml/models'),
  activateModel: (id: number, approvalId?: number) =>
    post<MLModel>(`/ml/models/${id}/activate`, approvalId === undefined ? undefined : { approval_id: approvalId }),
  rollbackModel: (id: number, approvalId: number) =>
    post<MLModel>(`/ml/models/${id}/rollback`, { approval_id: approvalId }),
  recordModelApproval: (body: ModelApprovalBody) =>
    post<{ approval_id: number; recorded_at: string; kind: string; target: string }>('/ml/approvals', body),
  train: (body: Record<string, unknown>) => post<MessageResponse>('/ml/train', body),
  predictionAccuracy: (modelId?: number) =>
    get<{
      evaluated_predictions: number
      correct: number
      /** null when nothing has been evaluated ("not enough data"), never 0 */
      accuracy: number | null
      avg_probability: number | null
      avg_actual_return: number | null
      overall_note?: string
      by_model?: {
        model_id: number
        name: string
        version: string
        horizon_days: number
        label_kind: string
        evaluated_predictions: number
        correct: number
        accuracy: number | null
      }[]
    }>(
      modelId ? `/ml/predictions/accuracy?model_id=${modelId}` : '/ml/predictions/accuracy',
    ),
  // Scores the whole watchlist now, ranked by probability — the "what should
  // I focus on" view. persist=true also feeds the accuracy metric above.
  predict: (persist = true) => post<PredictionRun[]>(`/ml/predict?persist=${persist}`),
  // The history behind the accuracy stat: every prediction the bot has ever
  // made, symbol-resolved, with the outcome once its horizon has elapsed.
  stockScoreRecipes: (symbol: string) => get<StockScoreRecipes>(`/ml/score-recipes/${encodeURIComponent(symbol)}`),
  stockScoreTrail: (symbol: string) => get<StockScoreTrail>(`/ml/score-trail/${encodeURIComponent(symbol)}`),
  // #390 S4 shared stock intelligence (owner-only today; a member gets 403 -> keep the old view).
  stockIntelligenceResolve: (symbol: string) =>
    get<StockIntelligenceResolve>(`/ml/stock-intelligence/resolve/${encodeURIComponent(symbol)}`),
  stockIntelligence: (securityId: number, opts: { horizon?: IntelHorizon[]; days?: number; limit?: number } = {}) =>
    get<StockIntelligenceDetail>(intelDetailPath(securityId, opts)),
  stockIntelligenceList: (q: StockIntelligenceQuery = {}) => get<StockIntelligenceCollection>(intelCollectionPath(q)),
  predictions: (limit = 100) => get<Prediction[]>(`/ml/predictions?limit=${limit}`),
  // "What if we judged this model on X days instead?" — read-only re-score
  // of every prediction on record against an arbitrary horizon.
  predictionAccuracyAtHorizon: (horizonDays: number) =>
    get<HorizonAccuracy>(`/ml/predictions/accuracy/horizon?horizon_days=${horizonDays}`),

  // -------------------------------------------------------- instruments --
  watchlist: () => get<Instrument[]>('/instruments/watchlist'),
  setWatchlist: (symbols: string[]) => put<Instrument[]>('/instruments/watchlist', { symbols }),
  syncInstruments: () => post<MessageResponse>('/instruments/sync'),
  instruments: (search: string, limit = 8) =>
    get<Instrument[]>(`/instruments?search=${encodeURIComponent(search)}&limit=${limit}`),

  // ---------------------------------------------- my watchlist (per person) --
  // Each signed-in person's own list (any role). Not the bot's global watchlist above.
  myWatchlist: () => get<MyWatchlist>('/me/watchlist'),
  myWatchlistSearch: (q: string) => get<WatchlistHit[]>(`/me/watchlist/search?q=${encodeURIComponent(q)}`),
  myWatchlistAdd: (symbol: string, note?: string) => post<MyWatchlistItem>('/me/watchlist', { symbol, note }),
  myWatchlistOutcomes: () => get<SavedIdeaOutcomes>('/me/watchlist/outcomes'),
  myWatchlistRemove: (symbol: string) => del<MyWatchlistItem>(`/me/watchlist/${encodeURIComponent(symbol)}`),
  /** Record a sale made in Groww: the stock leaves the tracker and its result is kept in Sold records. */
  myWatchlistSold: (symbol: string, body: { sell_price: number; sold_on?: string; quantity?: number; pending_qty?: number }) =>
    post<SoldRecord>(`/me/watchlist/${encodeURIComponent(symbol)}/sold`, body),
  myWatchlistSoldList: () => get<{ items: SoldRecord[] }>('/me/watchlist/sold'),
  // ------------------------------------------------ Groww holdings sync (owner only) --
  growwSync: () => post<GrowwSyncResult>('/groww/sync'),
  growwStatus: () => get<GrowwStatus>('/groww/status'),
  growwMatching: () => get<GrowwMatching>('/groww/matching'),
  /** #685: each Groww holding next to the tracker, and why they differ. Read-only. */
  growwReconcile: () => get<GrowwReconcile>('/groww/reconcile'),
  /** One Groww holding's Brain word and model score for each session since it started (#686). */
  growwHistory: (symbol: string) => get<GrowwHoldingHistory>(`/groww/history/${encodeURIComponent(symbol)}`),
  /** #687: Trade Activity, and the report backfill (preview writes nothing; apply needs the preview's token). */
  growwTrades: () => get<{ items: GrowwTrade[] }>('/groww/trades'),
  growwImportPreview: (file: File) => {
    const form = new FormData()
    form.append('file', file)
    return requestForm<ImportResult>('/groww/import/preview', form)
  },
  growwImportApply: (file: File, token: string) => {
    const form = new FormData()
    form.append('file', file)
    form.append('token', token)
    return requestForm<ImportResult>('/groww/import/apply', form)
  },
  /** #688: realized profit and estimated charges by sale date (IST). Read-only. */
  growwReport: (q: { period: string; start?: string; end?: string; link?: string }) => {
    const p = new URLSearchParams({ period: q.period })
    if (q.period === 'custom' && q.start && q.end) {
      p.set('start', q.start)
      p.set('end', q.end)
    }
    if (q.link && q.link !== 'all') p.set('link', q.link)
    return get<GrowwReport>(`/groww/report?${p.toString()}`)
  },
  growwMatch: (isin: string, instrumentId: number) =>
    post<unknown>(`/groww/matching/${encodeURIComponent(isin)}`, { instrument_id: instrumentId }),
  growwConfirmAll: () => post<unknown>('/groww/matching/confirm-all'),
  growwConfirmEmpty: (syncId: number) => post<unknown>(`/groww/syncs/${syncId}/confirm-empty`),
  /** Groww Tracker: each stock on the list followed like an open position. */
  myWatchlistTracker: () => get<WatchTracker>('/me/watchlist/tracker'),

  // ---------------------------------------------- saved screens (per person) --
  // A person's own named Discover filters (#310). The two digests are a Pro feature.
  mySavedScreens: () => get<SavedScreens>('/me/screens'),
  saveScreen: (name: string, spec: ScreenSpec) => post<SavedScreen>('/me/screens', { name, spec }),
  changeScreen: (id: number, body: { name?: string; spec?: ScreenSpec }) => patch<SavedScreen>(`/me/screens/${id}`, body),
  deleteScreen: (id: number) => del<{ deleted: boolean; id: number }>(`/me/screens/${id}`),
  screenDigest: (id: number) => get<ScreenDigest>(`/me/screens/${id}/digest`),
  watchlistDigest: () => get<ScreenDigest>('/me/watchlist/digest'),
  /** Edit one stock's Groww entry: buy price, shares, buy date (YYYY-MM-DD) and/or note. Only sent fields change. */
  myWatchlistUpdate: (
    symbol: string,
    body: { buy_price?: number | null; quantity?: number | null; bought_on?: string; note?: string | null },
  ) =>
    patch<MyWatchlistItem>(`/me/watchlist/${encodeURIComponent(symbol)}`, body),

  // -------------------------------------------------------- market data --
  candles: (symbol: string, limit = 11) =>
    get<Candle[]>(`/market-data/candles/${encodeURIComponent(symbol)}?interval=day&limit=${limit}`),
  shadowTest: () => get<ShadowTestView>('/brain/shadow-test'),
  company: (symbol: string) => get<CompanyView>(`/company/${encodeURIComponent(symbol)}`),
  companyResearchSample: () => get<CompanyResearchSample>('/company/research-sample'),
  compare: (symbols: string[]) => get<CompareView>(`/compare?symbols=${encodeURIComponent(symbols.join(','))}`),
  priceSnapshot: (symbol: string) =>
    get<PriceSnapshot>(`/market-data/snapshot/${encodeURIComponent(symbol)}`),
  backfill: (body: Record<string, unknown>) => post<MessageResponse>('/market-data/backfill', body),
  coverage: () =>
    get<{ symbol: string; candles: number; from: string | null; to: string | null }[]>(
      '/market-data/coverage',
    ),
  marketRegime: () => get<MarketRegime>('/market-data/regime'),
  mlThresholds: () => get<MlThresholds>('/ml/thresholds'),
  sectors: (symbols: string[]) =>
    get<Record<string, string | null>>(`/market-data/sectors?symbols=${encodeURIComponent(symbols.join(','))}`),

  // ------------------------------------------------------ notifications --
  telegramStatus: () =>
    get<{ ok: boolean; bot: string | null; error: string | null }>('/notifications/telegram/status'),
  telegramTest: () => post<MessageResponse>('/notifications/telegram/test'),
  alertSettings: () => get<AlertSettings>('/notifications/alert-settings'),
  saveAlertSettings: (body: AlertSettingsUpdate) => put<AlertSettings>('/notifications/alert-settings', body),

  // --------------------------------------------------- real buy/sell report --
  realReport: (params: { start?: string; end?: string } = {}) =>
    get<RealReport>(`/real-report${qs(params)}`),
  syncRealTrades: () => post<MessageResponse>('/real-report/sync'),
  importTradebook: (file: File) => {
    const form = new FormData()
    form.append('file', file)
    return requestForm<MessageResponse>('/real-report/import-tradebook', form)
  },
  realTax: (year: string) => get<RealTaxExport>(`/real-report/tax${qs({ year })}`),
  realTaxCsv: (year: string) => requestText(`/real-report/tax.csv${qs({ year })}`),

  // ------------------------------------------------------------ finance --
  uploadFinanceStatement: (file: File, password?: string) => {
    const form = new FormData()
    form.append('file', file)
    if (password) form.append('password', password)
    return requestForm<FinanceIngestResult>('/finance/statements', form)
  },
  financeTransactions: (params: FinanceFilters & { search?: string } = {}) =>
    get<FinanceTransaction[]>(`/finance/transactions${qs(params)}`),
  recategorizeFinanceTransaction: (id: number, category: string) =>
    patch<FinanceTransaction>(`/finance/transactions/${id}`, { category }),
  updateFinanceTransaction: (
    id: number,
    changes: Partial<{ category: string; amount: number; description: string; txn_date: string }>,
  ) => patch<FinanceTransaction>(`/finance/transactions/${id}`, changes),
  deleteFinanceTransaction: (id: number) => del<MessageResponse>(`/finance/transactions/${id}`),
  financeCategories: () => get<string[]>('/finance/categories'),
  // Always spans every month by design — see the backend endpoint's own
  // docstring. Still respects category/direction.
  financeMonthlySummary: (filters: Omit<FinanceFilters, 'month'> = {}) =>
    get<FinanceMonthlySummary[]>(`/finance/summary/monthly${qs(filters)}`),
  financeCategorySummary: (filters: Omit<FinanceFilters, 'category'> = {}) =>
    get<FinanceCategorySummary[]>(`/finance/summary/categories${qs(filters)}`),
  financeMonthlyCategorySummary: () =>
    get<FinanceMonthlyCategorySummary[]>('/finance/summary/monthly-categories'),
  financeMerchants: (filters: FinanceFilters = {}, topN = 20) =>
    get<FinanceMerchantSummary[]>(`/finance/merchants${qs({ ...filters, top_n: topN })}`),
  financeInsights: (filters: FinanceFilters = {}) => get<string[]>(`/finance/insights${qs(filters)}`),
  financeCalculation: (filters: FinanceFilters = {}) =>
    get<FinanceCalculationSummary>(`/finance/calculation${qs(filters)}`),
  financeNetWorth: (filters: FinanceFilters = {}) => get<FinanceNetWorth>(`/finance/net-worth${qs(filters)}`),
  financeStatements: () => get<FinanceIngestedFile[]>('/finance/statements'),
  financeDeletedStatements: () => get<FinanceIngestedFile[]>('/finance/statements?deleted=true'),
  // Soft delete — reversible via restoreFinanceStatement, so no confirmation
  // dialog is needed at the call site.
  deleteFinanceStatement: (id: number) => del<MessageResponse>(`/finance/statements/${id}`),
  restoreFinanceStatement: (id: number) => post<FinanceIngestedFile>(`/finance/statements/${id}/restore`),
  permanentlyDeleteFinanceStatement: (id: number, filename: string) =>
    del<MessageResponse>(`/finance/statements/${id}/permanent?confirm_filename=${encodeURIComponent(filename)}`),

  // -------------------------------------------------------- finance loans --
  financeLoans: () => get<FinanceLoan[]>('/finance/loans'),
  createFinanceLoan: (body: Record<string, unknown>) => post<FinanceLoan>('/finance/loans', body),
  updateFinanceLoan: (id: number, body: Record<string, unknown>) =>
    patch<FinanceLoan>(`/finance/loans/${id}`, body),
  deleteFinanceLoan: (id: number) => del<MessageResponse>(`/finance/loans/${id}`),

  // -------------------------------------------------------- mutual funds --
  mutualFundSearch: (q: string) => get<MutualFundSearchResult[]>(`/mutual-funds/search?q=${encodeURIComponent(q)}`),
  mutualFundHoldings: () => get<MutualFundHolding[]>('/mutual-funds/holdings'),
  createMutualFundHolding: (payload: {
    scheme_id: number
    units: number
    purchase_nav: number
    purchase_date: string
    notes?: string
  }) => post<MutualFundHolding>('/mutual-funds/holdings', payload),
  deleteMutualFundHolding: (id: number) => del<MessageResponse>(`/mutual-funds/holdings/${id}`),

  // ------------------------------------------------------- recurring bills --
  recurringBills: (month?: string) =>
    get<FinanceRecurringBill[]>(`/finance/recurring-bills${month ? `?month=${month}` : ''}`),
  createRecurringBill: (body: Record<string, unknown>) =>
    post<FinanceRecurringBill>('/finance/recurring-bills', body),
  addDefaultRecurringBills: () =>
    post<FinanceRecurringBill[]>('/finance/recurring-bills/defaults', {}),
  updateRecurringBill: (id: number, body: Record<string, unknown>) =>
    patch<FinanceRecurringBill>(`/finance/recurring-bills/${id}`, body),
  deleteRecurringBill: (id: number) => del<MessageResponse>(`/finance/recurring-bills/${id}`),
  payRecurringBill: (id: number, body: { month: string; amount: number; paid_at?: string }) =>
    post<FinanceRecurringBill>(`/finance/recurring-bills/${id}/pay`, body),
  unpayRecurringBill: (id: number, month: string) =>
    del<MessageResponse>(`/finance/recurring-bills/${id}/pay/${month}`),

  // ----------------------------------------------------------- daily spend --
  dailyCategories: () => get<FinanceDailyCategory[]>('/finance/daily-categories'),
  createDailyCategory: (name: string) =>
    post<FinanceDailyCategory>('/finance/daily-categories', { name }),
  deleteDailyCategory: (id: number) => del<MessageResponse>(`/finance/daily-categories/${id}`),
  createDailyExpense: (body: { category: string; amount: number; spent_at?: string; note?: string }) =>
    post<FinanceTransaction>('/finance/daily-expenses', body),

  // -------------------------------------------------------- finance rules --
  financeRules: () => get<FinanceCustomRule[]>('/finance/rules'),
  upsertFinanceRule: (keyword: string, category: string, priority = 90) =>
    put<FinanceRuleUpsertResult>('/finance/rules', { keyword, category, priority }),
  deleteFinanceRule: (keyword: string) =>
    del<MessageResponse>(`/finance/rules/${encodeURIComponent(keyword)}`),
  recategorizeFinanceRules: () => post<FinanceRecategorizeResult>('/finance/rules/recategorize'),

  // ----------------------------------------------------------- risk layer --
  riskLimits: () => get<CurrentLimits>('/risk/limits'),
  safetyState: () => get<SystemState>('/safety/state'),
  haltEntries: (reason: string) => post<SystemState>('/safety/halt', { reason }),
  resumeEntries: () => post<SystemState>('/safety/resume', {}),
  riskEvents: (limit = 50) => get<RiskEvent[]>(`/safety/risk-events?limit=${limit}`),

  // ----------------------------------------------------------- calibration --
  calibration: (source: 'signals' | 'predictions' = 'signals') =>
    get<CalibrationReport>(`/ml/calibration?source=${source}`),

  // ---------------------------------------------------------------- brain --
  brainModules: () => get<BrainModules>('/brain/modules'),
  setBrainModuleMode: (id: string, mode: 'on' | 'shadow' | 'off') =>
    put<{ module_id: string; mode: string }>(`/brain/modules/${id}`, { mode }),
  brainHealth: () => get<BrainHealth>('/brain/health'),
  // ux11: today's nightly ideas next to the previous trading day's (read only).
  brainBlockedIdeas: (days = 3) => get<BlockedIdeasSummary>(`/brain/blocked-ideas?days=${days}`),
  brainChanges: (runId: string) => get<BrainChanges>(`/brain/changes?run_id=${encodeURIComponent(runId)}`),
  brainEpisodes: () => get<BrainEpisode[]>('/brain/episodes'),
  brainTrack: (symbol: string) => get<BrainTrack>(`/brain/track/${encodeURIComponent(symbol)}`),
  // The brain's own score per day, from the same model as the stock page headline (not the cap-tier daily check).
  brainScoreTrail: (symbol: string) =>
    get<BrainScoreTrail>(`/brain/score-trail/${encodeURIComponent(symbol)}`),
  brainWhatIf: (symbol: string, qty: number, price?: number) =>
    post<BrainWhatIf>('/brain/whatif', { symbol, qty, price }),
  marketSession: () => get<MarketSession>('/market/session'),
  tradingRules: () => get<TradingRulesDto>('/config/trading-rules'),
  brainRuns: (limit = 10) => get<BrainRunSummary[]>(`/brain/runs?limit=${limit}`),
  brainLatestRun: (kind = 'nightly') => get<BrainRun>(`/brain/runs/latest?kind=${kind}`),
  brainRunMarket: (runId: string) => get<MarketContext>(`/brain/runs/${encodeURIComponent(runId)}/market`),
  // Queues a run and answers at once; poll brainRunGet until done/failed.
  brainRunNow: () => post<BrainRunQueued>('/brain/runs', { kind: 'nightly' }),
  brainRunGet: (runId: string) => get<BrainRun>(`/brain/runs/${encodeURIComponent(runId)}`),
  brainRunTrace: (runId: string) =>
    get<{ run_id: string; trace: BrainTraceEvent[] }>(`/brain/runs/${encodeURIComponent(runId)}/trace`),
  /** No `on`: a fresh live run (slow). `on` = a past IST day (YYYY-MM-DD): that day's stored nightly answer, read only (R05-T06). */
  brainWhy: (symbol: string, on?: string) =>
    get<BrainWhy>(`/brain/why/${encodeURIComponent(symbol.trim().toUpperCase())}${on ? `?on=${encodeURIComponent(on)}` : ''}`),
  // What the brain really sent, newest first (the top-bar bell). Read only; owner's area.
  brainAlerts: (limit = 20) => get<BrainAlertRecord[]>(`/brain/alerts?limit=${limit}`),
  brainAlertPreview: (runId: string) =>
    get<BrainAlertPreview>(`/brain/runs/${encodeURIComponent(runId)}/alerts`),
  brainAlertSend: (runId: string) =>
    post<BrainAlertSend>(`/brain/runs/${encodeURIComponent(runId)}/alerts/send`),
  brainOverrule: (id: number, word: string, reason: string) =>
    post<BrainDecision>(`/brain/decisions/${id}/overrule`, { word, reason }),
  // M09 learning loop: a read-only report plus proposals the owner can
  // accept or reject — accepting is the only thing that ever changes
  // behaviour (constitution C9).
  brainLearning: (since?: string) => get<BrainLearning>(`/brain/learning${since ? `?since=${since}` : ''}`),
  brainProposals: () => get<BrainProposal[]>('/brain/proposals'),
  brainProposalDecide: (id: number, action: 'accept' | 'reject', note: string) =>
    post<BrainProposal>(`/brain/proposals/${id}/${action}`, { note }),
  brainRevertBuyLevel: () => post<BrainProposal>('/brain/proposals/buy-level/revert', {}),

  // M18 go-live: comparison, the owner's stage, approvals.
  brainCompare: () => get<BrainCompare>('/brain/compare'),
  brainStage: () => get<BrainStage>('/brain/stage'),
  brainSetStage: (stage: BrainStageName, reason: string) => put<BrainStage>('/brain/stage', { stage, reason }),
  brainApprovals: () => get<BrainApproval[]>('/brain/approvals'),
  brainApprove: (id: number, note: string) => post<BrainApproval>(`/brain/approvals/${id}/approve`, { note }),
  brainReject: (id: number, reason: string) => post<BrainApproval>(`/brain/approvals/${id}/reject`, { reason }),

  // ---------------------------------------------- Portfolio > Reports (owner, read-only) --
  ideaReport: (q: IdeaReportQuery) => {
    const p = new URLSearchParams()
    if (q.from) p.set('from', q.from)
    if (q.to) p.set('to', q.to)
    for (const k of ['word', 'band', 'horizon', 'regime', 'outcome'] as const)
      for (const v of q[k] ?? []) p.append(k, String(v))
    if (q.current_only) p.set('current_only', 'true')
    if (q.mine_only !== undefined) p.set('mine_only', String(q.mine_only))
    return get<IdeaReport>(`/brain/idea-report?${p.toString()}`)
  },

  // ---------------------------------------------- brain observatory (owner, read-only) --
  obsDays: (from: string, to: string) => get<ObsDays>(`/brain/observatory/days?from=${from}&to=${to}`),
  // Horizon experiments (research ledger, owner-only): owner-selected 5- and 30-day picks, simulated.
  experimentsReport: () => get<ExperimentReport>('/experiments/report'),
  experimentsOutcomes: () => get<ExperimentOutcome[]>('/experiments/outcomes'),
  experimentsSelections: () => get<ExperimentSelection[]>('/experiments/selections'),
  experimentAddPick: (pick: ExperimentPickIn) => post<ExperimentSelection>('/experiments/selections', pick),
  experimentCorrectPick: (id: number, pick: ExperimentPickIn) =>
    post<ExperimentSelection>(`/experiments/selections/${id}/correct`, pick),
  obsLearning: (from: string, to: string) => get<ObsLearning>(`/brain/observatory/learning?from=${from}&to=${to}`),
  obsForwardGate: () => get<ObsForwardGate>('/brain/observatory/forward-gate'),
  obsRunsPage: (date: string, afterStartedAt?: string, afterId?: string) =>
    get<ObsRuns>(
      `/brain/observatory/runs?date=${date}` +
        (afterStartedAt && afterId
          ? `&after_started_at=${encodeURIComponent(afterStartedAt)}&after_id=${encodeURIComponent(afterId)}`
          : ''),
    ),
  obsRun: (runId: string) => get<ObsRunDetail>(`/brain/observatory/runs/${encodeURIComponent(runId)}`),
  obsStocks: (runId: string, symbol?: string, afterId?: number) =>
    get<ObsStocks>(
      `/brain/observatory/runs/${encodeURIComponent(runId)}/stocks?limit=500` +
        (symbol ? `&symbol=${encodeURIComponent(symbol.trim().toUpperCase())}` : '') +
        (afterId !== undefined ? `&after_id=${afterId}` : ''),
    ),
  obsStock: (runId: string, decisionId: number) =>
    get<ObsStockDetail>(`/brain/observatory/runs/${encodeURIComponent(runId)}/stocks/${decisionId}`),
  obsOutcomes: (from: string, to: string, category: 'practice' | 'backtest') =>
    get<ObsOutcomes>(`/brain/observatory/outcomes?from=${from}&to=${to}&category=${category}`),
  obsEffectiveness: () => get<{ claims: ObsClaim[] }>('/brain/observatory/effectiveness'),
  obsEvidenceIndex: () => get<EvidenceIndex>('/brain/observatory/evidence-index'),
  obsResearchJournal: () => get<ResearchJournal>('/brain/observatory/research-journal'),
  obsValidationRuns: () => get<ValidationRuns>('/brain/observatory/validation-runs'),
  obsEvidenceReport: (securityId: number, session: string) =>
    get<EvidenceReportData>(`/brain/observatory/evidence-report?security_id=${securityId}&session=${session}`),
  obsTimeline: (securityId: number, asKnownAt: string | null) =>
    get<EvidenceTimelineData>(
      `/brain/observatory/timeline?security_id=${securityId}` + (asKnownAt ? `&as_known_at=${encodeURIComponent(asKnownAt)}` : ''),
    ),
  obsScoreBands: (from: string, to: string) =>
    get<ObsScoreBands>(`/brain/observatory/score-bands?from=${from}&to=${to}`),

  // ---------------------------------------- paper trading observatory (owner, read-only, #284) --
  paperRuns: (horizonDays?: number) => get<PaperRuns>(`/paper/observatory/runs${horizonDays ? `?horizon_days=${horizonDays}` : ''}`),
  paperRun: (runId: number, filters: Record<string, string | number | boolean> = {}) =>
    get<PaperRunSummary>(`/paper/observatory/runs/${runId}${qs(filters)}`),
  paperPortfolio: (runId: number, portfolioId: number) =>
    get<PaperPortfolioDetail>(`/paper/observatory/runs/${runId}/portfolios/${portfolioId}`),
  paperFillTrace: (runId: number, fillId: number) =>
    get<PaperFillTrace>(`/paper/observatory/runs/${runId}/fills/${fillId}`),
  // daily forward observation; the review note is the only write
  paperForwardRuns: () => get<ForwardRuns>('/paper/observatory/forward'),
  paperToday: (runKey: string) => get<ForwardToday>(`/paper/observatory/forward/${encodeURIComponent(runKey)}/today`),
  paperDays: (runKey: string) => get<ForwardDays>(`/paper/observatory/forward/${encodeURIComponent(runKey)}/days`),
  paperDay: (runKey: string, day: string) =>
    get<ForwardDay>(`/paper/observatory/forward/${encodeURIComponent(runKey)}/days/${day}`),
  paperPositions: (runKey: string) =>
    get<PositionList>(`/paper/observatory/forward/${encodeURIComponent(runKey)}/positions`),
  paperPosition: (runKey: string, portfolio: string, securityId: number, openedOn: string) =>
    get<PositionHistory>(
      `/paper/observatory/forward/${encodeURIComponent(runKey)}/positions/${encodeURIComponent(portfolio)}/${securityId}?opened_on=${openedOn}`,
    ),
  paperChecks: (runKey: string) =>
    get<{ checks: ForwardCheck[] }>(`/paper/observatory/forward/${encodeURIComponent(runKey)}/checks`),
  paperSaveReview: (runKey: string, day: string, review: ForwardReview) =>
    put<ForwardReview>(`/paper/observatory/forward/${encodeURIComponent(runKey)}/days/${day}/review`, review),
}
