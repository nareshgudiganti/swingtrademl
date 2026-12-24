// Research journal (/trademind/research-journal, owner only, V2-M05-T02), in a real browser: answer first, a note that
// failed the checks marked, members and testers sent away, no sideways scroll on a phone. Fake backend, fictional notes.
//
// That the server itself refuses everyone but the owner is covered by
// backend/tests/test_brain_observatory_research_journal.py::test_no_one_but_the_owner_may_open_it.
import type { Page } from '@playwright/test'

import type { ResearchJournal } from '../src/trademind/researchJournal'
import { mockApi, type Role } from './support/mockApi'
import { expect, openPage, test } from './support/test'

const json = (body: unknown, status = 200) => ({ status, contentType: 'application/json', body: JSON.stringify(body) })

const note = {
  date: '2026-01-05', data: 'Demo prices', data_type: 'historical', period_from: '2024-01-01', period_to: '2024-06-30',
  validity: 'as_recorded', validity_note: '', valid: true, problems: [] as string[], withheld: false,
}

const JOURNAL: ResearchJournal = {
  state: 'ok',
  note: '',
  entries: [
    { ...note, id: 'RJ-901', kind: 'limitation', text: 'Demo: some made-up prices are missing.', sources: [{ path: `docs/brain/evidence/${'very_long_demo_name_'.repeat(5)}.md`, quote: 'Demo quoted words from a demo file.' }] },
    { ...note, id: 'RJ-902', kind: 'observation', text: 'Demo broken note.', valid: false, problems: ['The quoted words are not in docs/brain/DEMO.md.'], sources: [] },
  ],
  counts: { observation: 0, limitation: 1, invalid: 1 },
  limits: ['Demo limit: not advice.'],
}

async function setup(page: Page, role: Role = 'owner', status = 200, body: unknown = JOURNAL) {
  await mockApi(page, { role })
  const reads: string[] = []
  const writes: string[] = []
  page.on('request', (r) => {
    if (r.url().includes('/api/v1/') && r.method() !== 'GET') writes.push(`${r.method()} ${new URL(r.url()).pathname}`)
  })
  await page.route(
    (u) => u.pathname === '/api/v1/brain/observatory/research-journal',
    (r) => {
      reads.push(r.request().method())
      return r.fulfill(json(body, status))
    },
  )
  await page.addInitScript(() => localStorage.setItem('tm-look', 'new'))
  return { reads, writes }
}

const journal = (page: Page) => page.getByTestId('research-journal')

test.describe('Research journal', () => {
  test('owner: the answer first, the failed note marked, sources on request, nothing sent', async ({ page }) => {
    const { reads, writes } = await setup(page)
    await openPage(page, '/trademind/research-journal')
    await expect(page.getByTestId('journal-answer')).toHaveText('1 limit of our data and 0 things observed in past research.')
    await expect(page.getByTestId('journal-failed')).toHaveText('1 note failed the checks. Do not rely on it.')
    await expect(page.getByTestId('journal-invalid')).toContainText('The quoted words are not in docs/brain/DEMO.md.')
    await expect(page.getByTestId('subnav').getByRole('link', { name: 'Research journal' })).toHaveClass(/active/)
    const limit = page.getByTestId('journal-limitation')
    await expect(limit.getByText('Demo quoted words from a demo file.')).toBeHidden()
    await limit.getByText('Where this comes from').click()
    await expect(limit.getByText('Demo quoted words from a demo file.')).toBeVisible()
    expect(reads).toEqual(['GET'])
    expect(writes).toEqual([])
  })

  test('owner: a server problem says so and offers another try', async ({ page }) => {
    await setup(page, 'owner', 500, { detail: 'boom' })
    await openPage(page, '/trademind/research-journal')
    await expect(journal(page).getByRole('button', { name: 'Try again' })).toBeVisible()
    await expect(page.getByTestId('journal-answer')).toHaveCount(0)
  })

  test('at 375 px the page does not scroll sideways, even with a source open', async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 800 })
    await setup(page)
    await openPage(page, '/trademind/research-journal')
    await page.getByTestId('journal-limitation').getByText('Where this comes from').click()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
  })

  for (const role of ['member', 'tester'] as const) {
    test(`${role}: the address goes to Today and nothing is asked for`, async ({ page }) => {
      const { reads } = await setup(page, role)
      await openPage(page, '/trademind/research-journal')
      await expect(page).toHaveURL(/\/trademind$/)
      await expect(journal(page)).toHaveCount(0)
      expect(reads).toEqual([])
    })
  }
})
