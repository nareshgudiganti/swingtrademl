// #516: the owner's banner for urgent Telegram alerts that did not get through, in a real browser against the fake
// backend (fictional failure rows). "Got it" is kept in this browser only: no write is ever sent to the server.
import type { Page } from '@playwright/test'

import { mockApi, type Role } from './support/mockApi'
import { expect, test } from './support/test'

const ACK_KEY = 'tm.alertHealth.acked' // same key as src/trademind/alertHealthRules.ts
const SHOTS = process.env.E2E_SHOTS_DIR

const row = (id: string, over: Record<string, unknown> = {}) => ({
  id,
  state: 'gave_up',
  event: 'order',
  status: 503,
  attempts: 3,
  first_failed_at: '2026-12-08T04:30:00+00:00',
  last_attempt_at: '2026-12-08T04:36:00+00:00',
  retry_lost: false,
  ...over,
})

type Rows = ReturnType<typeof row>[]

/** Fake backend, new look, and a changeable alert-health answer. Returns the server writes and the reads seen. */
async function setup(page: Page, rows: { current: Rows }, role: Role = 'owner', extra: { recent?: Rows; last_success_at?: string | null } = {}) {
  const seen = { writes: [] as string[], healthReads: 0 }
  page.on('request', (r) => {
    if (r.url().includes('/api/v1/') && r.method() !== 'GET') seen.writes.push(`${r.method()} ${r.url()}`)
  })
  await mockApi(page, { role })
  await page.addInitScript(() => localStorage.setItem('tm-look', 'new'))
  await page.route(
    (u) => u.pathname === '/api/v1/admin/alert-health',
    (r) => {
      seen.healthReads += 1
      return r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ needs_attention: rows.current, recent: extra.recent ?? rows.current, last_success_at: extra.last_success_at ?? null }) })
    },
  )
  return seen
}

test.describe('urgent-alert banner (#516)', () => {
  test('owner sees it in plain words, "Got it" hides it in this browser only, a new failure brings it back', async ({ page }) => {
    const rows = { current: [row('a1'), row('b2', { state: 'permanent', event: 'error', status: 401, attempts: 1 })] }
    const seen = await setup(page, rows)
    await page.goto('/trademind')

    const banner = page.getByTestId('alert-health-banner')
    await expect(banner).toBeVisible()
    await expect(banner).toContainText("2 urgent Telegram alerts didn't reach your phone")
    await expect(banner).toContainText('About an order: Telegram was busy or down. We tried 3 times, then stopped.')
    await expect(banner).toContainText('Telegram refused it, so it will keep failing until the bot settings are fixed.')
    await expect(banner).not.toContainText('401')
    await expect(banner).not.toContainText('HTTP')
    if (SHOTS) await page.screenshot({ path: `${SHOTS}/alert-banner-desktop.png` })

    await page.getByTestId('alert-health-ack').click()
    await expect(banner).toBeHidden()
    expect(JSON.parse((await page.evaluate((k) => localStorage.getItem(k), ACK_KEY)) ?? '[]')).toEqual(['a1', 'b2'])

    // Still hidden after a reload: the acknowledgement is remembered in this browser.
    await page.reload()
    await expect(page.getByTestId('nav-today')).toBeVisible()
    await expect(banner).toBeHidden()

    // A new failure brings it back, for the new alert only.
    rows.current = [...rows.current, row('c3', { event: 'signal' })]
    await page.reload()
    await expect(banner).toBeVisible()
    await expect(banner).toContainText("1 urgent Telegram alert didn't reach your phone")
    await expect(banner).toContainText('About a new trade idea')

    expect(seen.writes, 'the banner must never write to the server').toEqual([])
  })

  test('nothing failed: no banner', async ({ page }) => {
    const seen = await setup(page, { current: [] })
    await page.goto('/trademind')
    await expect(page.getByTestId('nav-today')).toBeVisible()
    await expect.poll(() => seen.healthReads).toBeGreaterThan(0)
    await expect(page.getByTestId('alert-health-banner')).toHaveCount(0)
  })

  test('a member never sees it and the app never asks for it', async ({ page }) => {
    const seen = await setup(page, { current: [row('a1')] }, 'member')
    await page.goto('/trademind')
    await expect(page.getByTestId('nav-today')).toBeVisible()
    await expect(page.getByTestId('alert-health-banner')).toHaveCount(0)
    expect(seen.healthReads).toBe(0)
  })

  test('fits a 390px phone screen without sideways scrolling', async ({ browser }) => {
    const context = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true })
    const page = await context.newPage()
    await setup(page, { current: [row('a1')] })
    await page.goto('/trademind')
    const banner = page.getByTestId('alert-health-banner')
    await expect(banner).toBeVisible()
    const box = (await banner.boundingBox())!
    expect(box.x).toBeGreaterThanOrEqual(0)
    expect(box.x + box.width).toBeLessThanOrEqual(390)
    const sideways = await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth)
    expect(sideways, 'page scrolls sideways at 390px').toBe(false)
    const ack = (await page.getByTestId('alert-health-ack').boundingBox())!
    expect(ack.height).toBeGreaterThanOrEqual(24)
    if (SHOTS) await page.screenshot({ path: `${SHOTS}/alert-banner-phone.png` })
    await context.close()
  })
})

test.describe('Telegram card on Admin (#517)', () => {
  test('shows the last good send in IST and each failure in plain words, read only', async ({ page }) => {
    const lost = row('r9', { state: 'gave_up', retry_lost: true, attempts: 1, status: null, event: 'signal' })
    const seen = await setup(page, { current: [lost] }, 'owner', {
      recent: [row('n1', { state: 'retrying', attempts: 2, status: 429, last_attempt_at: '2026-12-08T05:00:00+00:00' }), lost],
      last_success_at: '2026-12-08T03:30:00+00:00',
    })
    await page.goto('/trademind/admin')
    const card = page.getByTestId('admin-telegram')
    await expect(card).toBeVisible()
    await expect(page.getByTestId('telegram-last-success')).toContainText('8 Dec, 9:00 am IST')
    const failures = page.getByTestId('telegram-failures').locator('tbody tr')
    await expect(failures).toHaveCount(2)
    await expect(failures.first()).toContainText('Still retrying (2 tries so far)')
    await expect(failures.first()).toContainText('Too many messages (429)')
    await expect(failures.nth(1)).toContainText('Not delivered (the retry was interrupted by a restart)')
    // The banner says the same about the lost retry.
    await expect(page.getByTestId('alert-health-banner')).toContainText('not delivered (the retry was interrupted by a restart)')
    if (SHOTS) await card.screenshot({ path: `${SHOTS}/admin-telegram-card.png` })
    expect(seen.writes, 'the Admin card must never write to the server').toEqual([])
  })

  test('says "Not recorded yet" and "no failures" when there is nothing to show', async ({ page }) => {
    await setup(page, { current: [] })
    await page.goto('/trademind/admin')
    await expect(page.getByTestId('telegram-last-success')).toHaveText('Not recorded yet')
    await expect(page.getByTestId('admin-telegram')).toContainText('No Telegram message failed in the last 24 hours.')
  })
})
