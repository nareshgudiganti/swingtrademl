// V3-UX-01 display fixes in a real browser: solid buttons are readable, a tester's Portfolio opens their test trades
// without a refused request, Admin stops calling old values live, and the ideas table fits a phone. Fake backend only.
import latestRun from './fixtures/brain-latest-run.json' with { type: 'json' }
import positions from './fixtures/positions.json' with { type: 'json' }
import { mockApi } from './support/mockApi'
import { expect, openPage, test } from './support/test'

test.beforeEach(({ page }) => page.addInitScript(() => localStorage.setItem('tm-look', 'new')))

test('solid buttons have white text, outline buttons do not', async ({ page }) => {
  await mockApi(page)
  await openPage(page, '/trademind/portfolio')
  const solid = page.locator('button.tm-btn:not(.tm-btn-ghost)', { hasText: 'Weekly' })
  await expect(solid).toHaveCSS('color', 'rgb(255, 255, 255)')
  await openPage(page, '/trademind/ai/INFY')
  await page.getByLabel("Day of the brain's answer").fill('2026-10-15')
  const ghost = page.getByRole('button', { name: 'Back to today' })
  await expect(ghost).toBeVisible()
  await expect(ghost).not.toHaveCSS('color', 'rgb(255, 255, 255)')
})

// The unselected filter buttons were white on white (review of #1268). They exist only with an open position.
test('filter buttons with an open test trade can be read', async ({ page }) => {
  await mockApi(page, { role: 'tester' })
  await page.route((u) => u.pathname === '/api/v1/portfolio/positions/detailed', (r) => r.fulfill({ json: positions }))
  await openPage(page, '/trademind/portfolio')
  for (const [name, on] of [['All (2)', true], ['Act today', false], ['Watch (', false], ['By stock', true], ['By sector', false]] as const) {
    const chip = page.locator('button.op-chip', { hasText: name })
    await expect(chip).toHaveAttribute('aria-pressed', String(on))
    await expect(chip).toHaveCSS('color', on ? 'rgb(255, 255, 255)' : 'rgb(42, 79, 214)')
    await expect(chip).toHaveCSS('background-color', on ? 'rgb(42, 79, 214)' : 'rgb(255, 255, 255)')
  }
})

test('a member who saved an idea is not told it is a real Groww share', async ({ page }) => {
  await mockApi(page, { role: 'member' })
  await page.route((u) => u.pathname === '/api/v1/me/watchlist/tracker', (r) => r.fulfill({ json: { as_of: '2026-10-16', horizon_days: 15, items: [] } }))
  await openPage(page, '/trademind/groww-tracker')
  await expect(page.locator('[data-page="groww-tracker"]')).toContainText('Nothing here places an order.')
  await expect(page.locator('.tmn-practice')).toHaveText('Stocks you follow')
  await expect(page.locator('body')).not.toContainText(/real Groww shares|Stocks you bought in Groww/)
})

test('a tester opens Portfolio and sees the test trades; nothing is refused', async ({ page }) => {
  const refused: string[] = []
  page.on('response', (r) => {
    if (r.status() === 403 && /\/(portfolio|brain\/idea-report)/.test(r.url())) refused.push(r.url())
  })
  await mockApi(page, { role: 'tester' })
  await openPage(page, '/trademind/portfolio')
  await expect(page.getByTestId('book-strip')).toContainText('Testing (Paper)')
  await expect(page.getByText('Manual practice trades in the shared test account.')).toBeVisible()
  await openPage(page, '/trademind/testing')
  await expect(page).toHaveURL(/\/trademind\/portfolio$/)
  expect(refused).toEqual([])
})

test('a member still gets the paper overview', async ({ page }) => {
  await mockApi(page, { role: 'member' })
  await openPage(page, '/trademind/portfolio')
  await expect(page.getByTestId('book-strip')).toContainText('Paper Overview')
})

test('Admin says its values are old once the server stops answering', async ({ page }) => {
  await page.clock.install({ time: new Date('2026-10-16T19:00:00+05:30') })
  await mockApi(page)
  await page.goto('/trademind/admin')
  const entries = page.getByTestId('admin-switches').locator('[data-row="entries"] .tmw3-badge')
  await expect(entries).toHaveClass(/tmw3-badge-green/)
  await expect(page.getByTestId('admin-switches')).toContainText('Live state')
  await page.route('**/api/v1/**', (r) => r.fulfill({ status: 503, json: { detail: 'down' } }))
  await page.clock.runFor(65_000)
  await expect(page.getByTestId('admin-switches')).toContainText('Not live: read at')
  await expect(page.getByTestId('stale-notice').first()).toBeVisible()
  await expect(entries).toHaveClass(/tmw3-badge-grey/)
})

// 390 px only: CI draws with a wider fallback font than the app's own, so narrower phones are checked by hand.
for (const width of [390]) {
  test(`Discover at ${width}px: the word and the score are both on screen`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 })
    await mockApi(page)
    // Every idea unapproved, as while no model is approved.
    const rec = { status: 'research_experiment', actionable: false, reasons: [{ code: 'x', text: 'No approved model yet.' }], experiment: 'e2e', validated_model: null }
    const decisions = latestRun.decisions.map((d) => (d.kind === 'idea' ? { ...d, recommendation: rec } : d))
    await page.route((u) => u.pathname === '/api/v1/brain/runs/latest', (r) => r.fulfill({ json: { ...latestRun, decisions } }))
    await page.goto('/trademind/opportunities')
    const row = page.getByTestId('discover-table').locator('tbody tr').filter({ has: page.getByTestId('experiment-tag') }).first()
    await expect(row).toBeVisible()
    const box = await row.locator('td').nth(3).locator('b').boundingBox()
    expect(box!.x + box!.width).toBeLessThanOrEqual(width)
  })
}
