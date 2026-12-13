// #335: the owner's "Who can use what" admin tab in a real browser, against a fake server that follows
// docs/design/capability-registry-contract.md. Fictional data only. Every write must carry the two-step token.
import type { Page, Request } from '@playwright/test'

import { mockApi } from './support/mockApi'
import { expect, test } from './support/test'

const TOKEN = 'fake-step-up-token'

function fakeRegistry() {
  const caps = [
    {
      id: 'picks.sizing', label: 'Suggested quantity and ₹ amount', description: "Splits a budget the user types in across today's picks.",
      group: 'Picks', module: null, kind: 'plan', protected: false, default: true, env_var: null,
      deployment: { allowed: true, source: 'default' }, override: null as unknown,
      plans: { free: { allowed: false, source: 'default' }, pro: { allowed: true, source: 'default' } }, routes: ['GET /signals/top-picks'],
    },
    {
      id: 'account.open_signup', label: 'Open sign-up', description: 'Anyone can create an account without an invite.',
      group: 'Account', module: null, kind: 'switch', protected: false, default: false, env_var: 'ALLOW_SIGNUP',
      deployment: { allowed: true, source: 'env' }, override: null as unknown, plans: null, routes: [],
    },
    {
      id: 'orders.real_holdings', label: 'Real orders from My Holdings', description: 'Buy and sell real holdings from the app.',
      group: 'Orders', module: null, kind: 'switch', protected: true, default: false, env_var: 'ALLOW_REAL_HOLDINGS_ORDERS',
      deployment: { allowed: false, source: 'default' }, override: null as unknown, plans: null, routes: [],
    },
  ]
  const changes: Record<string, unknown>[] = []
  const writes: { method: string; path: string; mfa: string | null; body: unknown }[] = []
  return { caps, changes, writes }
}

async function setup(page: Page) {
  const reg = fakeRegistry()
  await mockApi(page, { role: 'owner' })
  await page.addInitScript(() => localStorage.setItem('tm-look', 'new'))
  await page.route(
    (u) => u.pathname === '/api/v1/admin/mfa',
    (r) => r.fulfill({ json: { enrolled: true } }),
  )
  await page.route(
    (u) => u.pathname === '/api/v1/admin/mfa/verify',
    (r) => r.fulfill({ json: { step_up_token: TOKEN } }),
  )
  await page.route(
    (u) => u.pathname.startsWith('/api/v1/admin/capabilities'),
    async (r) => {
      const req: Request = r.request()
      const url = new URL(req.url())
      const path = url.pathname.replace('/api/v1', '')
      if (req.method() === 'GET' && path === '/admin/capabilities') return r.fulfill({ json: { plans: ['free', 'pro'], capabilities: reg.caps } })
      if (req.method() === 'GET' && path === '/admin/capabilities/audit') return r.fulfill({ json: { changes: [...reg.changes].reverse() } })
      const body = req.postDataJSON?.() ?? null
      reg.writes.push({ method: req.method(), path, mfa: req.headers()['x-admin-mfa'] ?? null, body })
      const m = path.match(/^\/admin\/capabilities\/([^/]+)\/override$/)
      if (m && req.method() === 'PUT') {
        const cap = reg.caps.find((c) => c.id === m[1])!
        if (cap.protected) return r.fulfill({ status: 409, json: { detail: 'That one is protected.' } })
        cap.override = body.state === 'off' ? { state: 'off', reason: body.reason, by: 'ficto-owner', at: '2026-12-09T10:00:00+05:30' } : null
        reg.changes.push({
          id: 9000 + reg.changes.length, ts: '2026-12-09T10:00:00+05:30', actor: 'ficto-owner', action: 'capability.override',
          target: cap.id, before: { state: null, reason: null }, after: { state: body.state === 'off' ? 'off' : null, reason: body.reason },
        })
        return r.fulfill({ json: cap })
      }
      return r.fulfill({ status: 404, json: { detail: 'Not found.' } })
    },
  )
  return reg
}

async function openAccessTab(page: Page) {
  await page.goto('/trademind/people')
  await page.getByLabel('Six-digit code').fill('123456')
  await page.getByRole('button', { name: 'Continue' }).click()
  await page.getByRole('tab', { name: 'Who can use what' }).click()
  await expect(page.getByRole('heading', { name: 'Who can use what' })).toBeVisible()
}

test.describe('who can use what (#335 admin)', () => {
  test('owner sees each answer in plain words, switches one off with a reason and the two-step token, and sees it in the history', async ({ page }) => {
    const reg = await setup(page)
    await openAccessTab(page)

    const sizing = page.getByTestId('capability-picks.sizing')
    await expect(sizing).toContainText('No (normal setting)')
    await expect(sizing).toContainText('Yes (normal setting)')

    // Protected: shown, never changeable.
    const real = page.getByTestId('capability-orders.real_holdings')
    await expect(real).toContainText('Protected: changed only in code')
    await expect(real.getByRole('button')).toHaveCount(0)

    const signup = page.getByTestId('capability-account.open_signup')
    await expect(signup).toContainText('On for everyone (server setting)')
    await expect(signup.getByRole('button', { name: 'Switch on' })).toHaveCount(0)
    await signup.getByRole('button', { name: 'Switch off for everyone' }).click()
    const send = signup.getByRole('button', { name: 'Switch off for everyone' })
    await expect(send).toBeDisabled() // a reason is required first
    await signup.getByLabel('Why switch it off for everyone?').fill('pausing sign-ups for the weekend')
    await send.click()

    await expect(signup).toContainText('Off for everyone: you switched it off')
    await expect(page.getByTestId('capability-history')).toContainText(
      'Open sign-up switched off for everyone. Why: pausing sign-ups for the weekend',
    )
    expect(reg.writes).toEqual([
      {
        method: 'PUT',
        path: '/admin/capabilities/account.open_signup/override',
        mfa: TOKEN,
        body: { state: 'off', reason: 'pausing sign-ups for the weekend' },
      },
    ])
  })

  test('fits a 390px phone screen without sideways scrolling', async ({ browser }) => {
    const context = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true })
    const page = await context.newPage()
    await setup(page)
    await openAccessTab(page)
    await expect(page.getByTestId('capability-picks.sizing')).toBeVisible()
    const sideways = await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth)
    expect(sideways, 'page scrolls sideways at 390px').toBe(false)
    await context.close()
  })
})
