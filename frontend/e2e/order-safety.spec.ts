// Browser regression coverage for the entry-safety remediation.
//
// The database concurrency itself is proved by backend integration tests. These tests protect the
// browser contract around it: ordinary owner screens must never revive the removed POST /orders path,
// and a buy refused because another entry holds the lock must stay visibly refused.
import type { BrainApproval, BrainStage } from '../src/api/types'
import { mockApi } from './support/mockApi'
import { expect, openPage, test } from './support/test'

const approval: BrainApproval = {
  id: 701,
  symbol: 'INFY',
  decision_day: '2026-11-16',
  price: 1500,
  stop_loss: 1440,
  take_profit: 1620,
  suggested_qty: 4,
  reason: 'The test brain still likes this idea.',
  status: 'pending',
  status_plain: 'Waiting for your OK',
  decided_by: null,
  decided_at: null,
  decided_note: null,
  position_id: null,
  result_note: null,
  created_at: '2026-11-16T09:00:00+05:30',
  valid_until: '2026-11-17T15:30:00+05:30',
  // Since #697 Go-live offers Approve only for an idea the server marks as an actionable recommendation.
  recommendation: {
    status: 'recommendation',
    actionable: true,
    reasons: [],
    experiment: null,
    validated_model: { model_name: 'e2e', model_version: 'v1', policy_code: 'p', evidence_path: 'e2e' },
  },
}

const approvalStage: BrainStage = {
  stage: 'approval',
  plain: 'Your OK is required before anything is bought.',
  finished: 30,
  finished_blocked: 0,
  needed: 30,
  ready: true,
  sealed: false,
  trial_plain: null,
  history: [],
}

function watchForLegacyOrderPosts(page: Parameters<typeof mockApi>[0]) {
  const calls: string[] = []
  page.on('request', (request) => {
    const url = new URL(request.url())
    if (request.method() === 'POST' && url.pathname === '/api/v1/orders') calls.push(request.url())
  })
  return calls
}

test('owner screens never call the removed manual order endpoint', async ({ page }) => {
  const legacyOrderPosts = watchForLegacyOrderPosts(page)
  await mockApi(page)

  for (const path of ['/trademind', '/trademind/positions', '/trademind/holdings', '/trademind/control']) {
    await openPage(page, path)
    await expect(page.getByTestId('nav-today'), path).toBeVisible()
  }

  expect(legacyOrderPosts).toEqual([])
})

test('a busy entry refusal stays visible and never falls back to POST /orders', async ({ page }) => {
  const legacyOrderPosts = watchForLegacyOrderPosts(page)
  await mockApi(page)

  await page.route('**/api/v1/brain/stage', (route) => route.fulfill({ json: approvalStage }))
  await page.route('**/api/v1/brain/approvals', (route) => route.fulfill({ json: [approval] }))
  await page.route('**/api/v1/brain/approvals/701/approve', (route) =>
    route.fulfill({
      status: 409,
      json: {
        detail:
          'Another entry was being placed at the same moment, so nothing was bought, to keep the account limits safe.',
      },
    }),
  )

  await openPage(page, '/trademind/golive')
  await expect(page.getByRole('heading', { name: 'Go-live' })).toBeVisible()
  await expect(page.getByText('INFY', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Approve', exact: true }).click()

  const dialog = page.getByRole('dialog', { name: 'Approve INFY?' })
  await dialog.getByRole('button', { name: 'Approve', exact: true }).click()
  await expect(dialog).toContainText('Another entry was being placed at the same moment')
  await expect(dialog).toContainText('nothing was bought')
  await expect(dialog).toBeVisible()
  expect(legacyOrderPosts).toEqual([])
})
