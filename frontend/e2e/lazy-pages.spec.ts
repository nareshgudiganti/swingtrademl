// Screens load the first time they are opened (src/lib/lazyPage.tsx). A screen whose file cannot be fetched (for
// example, a deploy replaced the files while the tab was open) reloads the page once; if it still fails, it says
// so in plain words and the menu keeps working. Fake backend only.
import { mockApi } from './support/mockApi'
import { expect, openPage, test } from './support/test'

test('a screen file that cannot be fetched reloads once, then says so in plain words', async ({ page }) => {
  await mockApi(page, { role: 'owner' })
  await page.addInitScript(() => localStorage.setItem('tm-look', 'new'))
  let loads = 0
  page.on('load', () => loads++)
  await page.route(/\/assets\/WatchlistNew-[^/]+\.js$/, (r) => r.fulfill({ status: 404, body: 'gone' }))

  await openPage(page, '/trademind/watchlist')
  await expect(page.getByTestId('page-load-failed')).toBeVisible({ timeout: 15_000 })
  await expect(page.getByText('This screen could not be loaded. Check your internet connection, then reload the page.')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Reload' })).toBeVisible()
  expect(loads, 'one reload, never a loop').toBe(2)
  await expect(page.getByTestId('nav-today')).toBeVisible() // the menu still works
})
