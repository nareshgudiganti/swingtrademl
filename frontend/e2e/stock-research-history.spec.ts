// V2-M06-T02: the owner's "Research history" tab on the stock's full-analysis page (New look), in a real browser:
// answer first, keyboard reaches it, no sideways scroll on a phone, members and testers get no tab and send no
// owner-only request. Fake backend, made-up records.
//
// That the server itself refuses everyone but the owner the timeline is covered by the backend's Observatory tests.
import type { Page } from '@playwright/test'

import type { IntelScore, StockIntelligenceDetail } from '../src/api/stockIntelligence'
import type { EvidenceTimelineData, TimelineEvent } from '../src/trademind/evidenceTimeline'
import { mockApi, type Role } from './support/mockApi'
import { expectFits, PHONE_USE } from './support/phoneFit'
import { expect, test } from './support/test'

const SECURITY_ID = 4242
const json = (body: unknown, status = 200) => ({ status, contentType: 'application/json', body: JSON.stringify(body) })

const event = (session_date: string, id: number, text: string): TimelineEvent => ({
  session_date, known_at: `${session_date}T19:00:00+05:30`, kind: 'score', horizon_days: 5, source: 'score_ledger',
  trace: { table: 'score_ledger', id }, text,
})

const TIMELINE: EvidenceTimelineData = {
  security_id: SECURITY_ID, symbol: 'INFY', basis: "today's view", book: 'paper', audience: 'owner',
  window: { since: '2026-09-03', until: '2026-10-16' }, truncated: false,
  events: [
    event('2026-09-18', 1, 'Demo: 5-day score 0.5800 (made_up_source_with_a_very_long_name_that_has_no_spaces_at_all, revision 1)'),
    event('2026-10-16', 2, 'Demo: 5-day score 0.6400 (v1_scan, revision 1)'),
  ],
}

const horizon = (h: 5 | 10 | 15) => ({
  horizon_days: h, research_only: h !== 5, status: 'no_record' as const, latest: null, latest_is_latest_session: false,
  record_history: [], score_history: [], outcomes: { research_records: [] }, truncated: false,
})

// The daily scan's scores, as listed in TIMELINE. They exist without a nightly research record.
const savedScore = (session_date: string, id: number, score: number): IntelScore => ({
  source: 'score_ledger', ledger_source: 'v1_scan', provenance: { table: 'score_ledger', id }, session_date,
  horizon_days: 5, score, status: 'scored', model: { id: null, name: null, version: null },
  revision: 1, actionable: false, label: 'A recorded score: not advice.',
})

const DETAIL: StockIntelligenceDetail = {
  states: { resolved: 'yes', coverage: 'covered', score: 'unavailable', freshness: 'stale' },
  identity: { security_id: SECURITY_ID, symbol: 'INFY', name: 'Infosys', status: 'active' },
  context: { state: 'stale', latest_bar_date: '2026-10-09', latest_close: 1490, latest_closed_session: '2026-10-16', source: 'stored' },
  window: { since: '2026-09-03', until: '2026-10-16', max_sessions: 30, limit_per_list: 30 },
  horizons: { '5': { ...horizon(5), score_history: [savedScore('2026-10-16', 2, 0.64), savedScore('2026-09-18', 1, 0.58)] }, '10': horizon(10), '15': horizon(15) },
  limitations: ['Demo limitation: the history before September is not stored.'],
  audience: 'owner',
  data_checks: {
    session: '2026-10-16',
    data_quality: { symbol: 'INFY', as_of: '2026-10-16', score: 0.4, fresh: false, last_bar_date: '2026-10-09', components: [] },
    eligibility: { status: 'eligible', reasons: [], details: [] },
    score_gap: { code: 'unknown', text: 'Demo reason for no score.' },
  },
}

const ANALYSIS = '/trademind/stock/INFY/analysis'

async function setup(page: Page, opts: { role?: Role; timelineStatus?: number } = {}) {
  await mockApi(page, { role: opts.role ?? 'owner' })
  const asked: string[] = []
  const writes: string[] = []
  page.on('request', (r) => {
    const path = new URL(r.url()).pathname
    if (path.startsWith('/api/v1/') && r.method() !== 'GET') writes.push(`${r.method()} ${path}`)
    if (/observatory\/timeline|stock-intelligence/.test(path)) asked.push(path)
  })
  await page.route(
    (u) => u.pathname.startsWith('/api/v1/ml/stock-intelligence/'),
    (r) =>
      r.fulfill(json(r.request().url().includes('/resolve/') ? { symbol: 'INFY', security_id: SECURITY_ID } : DETAIL)),
  )
  const status = opts.timelineStatus ?? 200
  await page.route(
    (u) => u.pathname === '/api/v1/brain/observatory/timeline',
    (r) => r.fulfill(json(status === 200 ? TIMELINE : { detail: 'Demo failure' }, status)),
  )
  await page.addInitScript(() => localStorage.setItem('tm-look', 'new'))
  return { asked, writes }
}

const history = (page: Page) => page.getByTestId('research-history')
const HEADLINE = /Saved research for INFY in this period runs from 18 Sept? 2026 to 16 Oct 2026\./

test.describe('Stock page: research history', () => {
  test('owner on a computer: the keyboard reaches the tab, the answer comes first, nothing is sent', async ({ page }) => {
    const { asked, writes } = await setup(page)
    await page.goto(ANALYSIS)
    await expect(page.getByTestId('tab-history')).toHaveAttribute('aria-selected', 'false')
    expect(asked).toEqual([])

    await page.getByTestId('tab-company').focus()
    await page.keyboard.press('Tab')
    await expect(page.getByTestId('tab-history')).toBeFocused()
    await page.keyboard.press('Enter')

    await expect(page).toHaveURL(/tab=history/)
    await expect(page.getByTestId('tab-history')).toHaveAttribute('aria-selected', 'true')
    await expect(page.getByTestId('history-answer')).toContainText(HEADLINE)
    await expect(page.getByTestId('history-missing')).toContainText('No 5-day research record is on file.')
    await expect(page.getByTestId('history-missing')).toContainText('Prices are out of date: the latest on file is 09 Oct 2026.')
    await expect(page.getByTestId('evt-event')).toHaveCount(2)
    // The list shows 5-day scores, so the page never says there is none.
    await expect(page.getByTestId('state-score')).toContainText('A saved 5-day score is on file from 16 Oct 2026: 64 out of 100')
    await expect(history(page)).not.toContainText('No 5-day score is on file')
    await expect(history(page)).not.toContainText('Demo reason for no score.')
    await expect(page.getByTestId('history-limits')).toContainText('Demo limitation')
    await expect(page.getByTestId('analysis-answer')).toHaveCount(0)
    expect(writes).toEqual([])
  })

  test('owner: a failed read says so, offers another try, and claims nothing is missing', async ({ page }) => {
    await setup(page, { timelineStatus: 500 })
    await page.goto(`${ANALYSIS}?tab=history`)
    await expect(history(page)).toContainText('This does not mean nothing was saved.')
    await expect(history(page).getByRole('button', { name: 'Try again' })).toBeVisible()
    await expect(page.getByTestId('history-answer')).toHaveCount(0)
  })

  test('owner: a stock that is not in the latest run has a way to its history', async ({ page }) => {
    await setup(page)
    await page.goto('/trademind/stock/OTHERCO')
    await page.getByTestId('history-link').click()
    await expect(page).toHaveURL(/stock\/OTHERCO\/analysis\?tab=history/)
    await expect(history(page)).toBeVisible()
    await expect(page.getByText('OTHERCO is not in the brain’s latest run')).toBeVisible()
  })

  for (const role of ['member', 'tester'] as const) {
    test(`${role}: no tab, a typed address shows the decision, and no history is asked for`, async ({ page }) => {
      const { asked } = await setup(page, { role })
      await page.goto(`${ANALYSIS}?tab=history`)
      await expect(page.getByTestId('analysis-answer')).toBeVisible()
      await expect(page.getByTestId('tab-history')).toHaveCount(0)
      await expect(history(page)).toHaveCount(0)
      await page.waitForLoadState('networkidle')
      expect(asked.filter((p) => /timeline|resolve/.test(p))).toEqual([])
    })
  }
})

test.describe('Stock page: research history on a phone', () => {
  test.use(PHONE_USE)

  test('owner: the tab is there and the page does not scroll sideways', async ({ page }) => {
    await setup(page)
    await page.goto(ANALYSIS)
    await page.getByTestId('tab-history').tap()
    await expect(page.getByTestId('history-answer')).toContainText(HEADLINE)
    await expect(page.getByTestId('evt-event')).toHaveCount(2)
    // The tapped tab stays readable (dark, not the app-wide pale hover).
    await expect(page.getByTestId('tab-history')).toHaveCSS('background-color', 'rgb(26, 31, 54)')
    await expectFits(page, 'research history')
  })

  test('member: the page fits and has no history tab', async ({ page }) => {
    await setup(page, { role: 'member' })
    await page.goto(`${ANALYSIS}?tab=history`)
    await expect(page.getByTestId('analysis-answer')).toBeVisible()
    await expect(page.getByTestId('tab-history')).toHaveCount(0)
  })
})
