// #852 on the new-look History page, in a real browser against the fake backend (fictional trades; nothing reaches
// production): the owner sees "Finished trades by period", can pick one financial year (the FY split), and the file
// the button downloads keeps the server's byte-order mark and ends with the same total the card shows.
import { mockApi } from './support/mockApi'
import { expect, test } from './support/test'

const totals = { trades: 3, wins: 2, gross_inr: '4200.00', charges_inr: '210.50', net_inr: '3989.50', net_differs_from_stored: 0 }
const report = {
  period: 'fy',
  periods: [
    { key: '2025-26', label: 'FY 2025-26', first_day: '2025-04-01', last_day: '2026-03-31', trades: 1, wins: 1, gross_inr: '1500.00', charges_inr: '70.00', net_inr: '1430.00', net_differs_from_stored: 0 },
    { key: '2026-27', label: 'FY 2026-27', first_day: '2026-04-01', last_day: '2027-03-31', trades: 2, wins: 1, gross_inr: '2700.00', charges_inr: '140.50', net_inr: '2559.50', net_differs_from_stored: 0 },
  ],
  totals,
  rows: [], rows_total: 3, rows_truncated: false,
  financial_year_note: 'Indian financial years run 1 April to 31 March.',
  definitions: { net: 'After costs: before costs minus costs.' },
}
const csv = '\ufeffExit date,Symbol,Net\n2026-05-04,FICTOA,1000.00\n2026-06-04,FICTOB,1559.50\n2026-02-04,FICTOC,1430.00\nAll of these,,3989.50\n'

test('owner: New-look History shows the card, the FY split, and a file whose total equals the card', async ({ page }) => {
  await mockApi(page, { role: 'owner' })
  await page.addInitScript(() => localStorage.setItem('tm-look', 'new'))
  await page.route((u) => u.pathname === '/api/v1/portfolio/paper-report', (r) => r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(report) }))
  await page.route((u) => u.pathname === '/api/v1/portfolio/paper-report.csv', (r) => r.fulfill({ status: 200, contentType: 'text/csv; charset=utf-8', body: csv }))
  await page.goto('/trademind/records')
  await expect(page.locator('[data-page="history-new"]')).toBeVisible()
  const card = page.getByText('Finished trades by period')
  await expect(card).toHaveCount(1)
  await expect(page.getByTestId('paper-report-table')).toBeVisible()
  await expect(page.getByTestId('paper-report-table')).toContainText('FY 2025-26')
  await expect(page.getByTestId('paper-report-table')).toContainText('FY 2026-27')
  const cardTotal = (await page.getByTestId('paper-report-table').locator('tbody tr').last().locator('td').last().innerText()).replace(/[^0-9.]/g, '')
  const [download] = await Promise.all([page.waitForEvent('download'), page.getByTestId('paper-report-download').click()])
  const path = await download.path()
  const bytes = (await import('node:fs')).readFileSync(path!)
  expect(Array.from(bytes.subarray(0, 3))).toEqual([0xef, 0xbb, 0xbf])
  const lastLine = bytes.toString('utf8').trim().split('\n').at(-1)!
  expect(lastLine.split(',').at(-1)!.replace(/[^0-9.]/g, '')).toBe(cardTotal)
  await page.screenshot({ path: '../../shots-390/history-paper-report.png', fullPage: false })
})
