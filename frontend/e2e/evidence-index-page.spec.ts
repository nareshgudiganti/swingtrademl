// Evidence index (/trademind/evidence-index, owner only, both looks), in a real browser: the stored research evidence in
// one list, in plain words: what has been proved, which data has been looked at, which tools hold evidence. Read only:
// each value is shown as stored, a blank is "Not recorded", unreadable source rows are counted, never hidden. Fake
// backend, fictional entries.
//
// This checks the screen only. That the server itself refuses everyone but the owner is covered by
// backend/tests/test_brain_observatory_evidence_index.py::test_no_one_but_the_owner_may_open_it.
import type { Page } from '@playwright/test'

import type { EvidenceIndex } from '../src/trademind/evidenceIndex'
import { mockApi, type Role } from './support/mockApi'
import { expect, openPage, test } from './support/test'

const json = (body: unknown, status = 200) => ({ status, contentType: 'application/json', body: JSON.stringify(body) })

const INDEX: EvidenceIndex = {
  sections: [
    {
      id: 'verdicts',
      title: 'What has been proved',
      state: 'ok',
      note: '',
      built: '2026-12-18',
      skipped_rows: 0,
      items: [
        { what: 'Five-day score beats picking every stock', when: '2026-11-25', period: '2023-07-01 to 2025-01-31', status: 'Not proved', where: 'docs/brain/evidence/fd_v1/', note: 'Reviewed by the owner on 3 Dec.' },
        // Blanks (empty or only spaces) are said, not left as an empty cell.
        { what: '', when: '2026-12-02', period: '   ', status: 'Proved', where: 'registry row 7', note: '' },
      ],
    },
    {
      id: 'ledger',
      title: 'Data that has been looked at',
      state: 'ok',
      note: '',
      built: null,
      skipped_rows: 2,
      items: [
        { what: 'Horizon grid', when: '2026-10-26', period: '2025-08-01 to 2025-12-31', status: 'Used to pick the 5-day horizon', where: 'docs/brain/evidence/horizon_grid.json', note: '' },
      ],
    },
    { id: 'tools', title: 'Research tools', state: 'not_recorded', note: '', built: null, skipped_rows: 0, items: [] },
  ],
  limits: ['Text only: nothing here runs or judges anything.', 'Dates are as stored, not checked again.'],
}

type Opts = { body?: unknown; status?: number; failFirst?: number }

/** GET /brain/observatory/evidence-index (every call recorded); `failFirst` answers that many calls with a 500 first. */
async function setup(page: Page, role: Role = 'owner', o: Opts = {}) {
  await mockApi(page, { role })
  const reads: number[] = []
  const writes: string[] = []
  page.on('request', (r) => {
    if (r.url().includes('/api/v1/') && r.method() !== 'GET') writes.push(`${r.method()} ${new URL(r.url()).pathname}`)
  })
  await page.route(
    (u) => u.pathname === '/api/v1/brain/observatory/evidence-index',
    (r) => {
      reads.push(reads.length + 1)
      if (o.failFirst && reads.length <= o.failFirst) return r.fulfill(json({ detail: 'boom' }, 500))
      return r.fulfill(json(o.body ?? INDEX, o.status ?? 200))
    },
  )
  return { reads, writes }
}

const look = (page: Page, which: 'new' | 'classic') => page.addInitScript((l) => localStorage.setItem('tm-look', l), which)
const page$ = (page: Page) => page.getByTestId('evidence-index')
const rows = (page: Page, id: string) => page.getByTestId(`evidence-${id}`).locator('tbody tr')

async function openIndex(page: Page) {
  await openPage(page, '/trademind/evidence-index')
  await expect(page$(page)).toBeVisible()
}

test.describe('Evidence index', () => {
  test('owner: the three lists as stored, with blanks said as "Not recorded" and unreadable rows counted', async ({ page }) => {
    await look(page, 'new')
    const { reads, writes } = await setup(page)
    await openIndex(page)
    await expect(page$(page)).toContainText('Owner only · Read only · Nothing here runs or changes anything')
    await expect(page$(page)).toContainText('This lists the stored evidence in one place: what it is, when, what it showed and where to find it.')
    // The owner's menu offers the page under Evidence, and marks it as the one open.
    await expect(page.getByTestId('subnav').getByRole('link', { name: 'Evidence index' })).toHaveClass(/active/)

    const verdicts = page.getByTestId('evidence-verdicts')
    await expect(verdicts.getByRole('heading', { name: 'What has been proved' })).toBeVisible()
    await expect(verdicts).toContainText('Each claim the research has tested, and whether it was proved. Only reviewed results appear here.')
    await expect(verdicts).toContainText('Index built 2026-12-18.')
    await expect(verdicts.locator('thead th')).toHaveText(['What it is', 'Date', 'Period of data', 'Result', 'Where it lives'])
    await expect(rows(page, 'verdicts')).toHaveText([
      'Five-day score beats picking every stockReviewed by the owner on 3 Dec.2026-11-252023-07-01 to 2025-01-31Not proveddocs/brain/evidence/fd_v1/',
      'Not recorded2026-12-02Not recordedProvedregistry row 7',
    ])
    await expect(page.getByTestId('evidence-verdicts-skipped')).toHaveCount(0)

    // The ledger's column is a note, never a verdict; unreadable source rows are counted, not hidden.
    const ledger = page.getByTestId('evidence-ledger')
    await expect(ledger.locator('thead th').nth(3)).toHaveText('What it decided (ledger note)')
    await expect(ledger).toContainText('Looked-at data can no longer be used as a fair test.')
    await expect(page.getByTestId('evidence-ledger-skipped')).toHaveText('2 rows in the source file could not be read and are left out.')
    await expect(ledger).not.toContainText('Index built')
    await expect(rows(page, 'ledger')).toHaveCount(1)

    // Nothing stored for the tools list: said, with no empty table.
    const tools = page.getByTestId('evidence-tools')
    await expect(tools.locator('[data-state="not-recorded"]')).toHaveText('Not recorded')
    await expect(tools.locator('table')).toHaveCount(0)

    await expect(page.getByTestId('evidence-limits').locator('li')).toHaveText(INDEX.limits)
    expect(reads).toEqual([1])
    expect(writes).toEqual([])
  })

  test('owner: a list the server explains, one unreadable row, and a list the page has no words for', async ({ page }) => {
    await look(page, 'new')
    await setup(page, 'owner', {
      body: {
        sections: [
          { id: 'tools', title: 'Research tools', state: 'ok', note: '', built: '2026-12-20', skipped_rows: 1, items: [{ what: 'Selection lab', when: '2026-10-29', period: '', status: 'Frozen', where: 'backend/research/selection_lab', note: '' }] },
          { id: 'ledger', title: 'Data that has been looked at', state: 'not_recorded', note: 'The ledger file is missing on this server.', built: null, skipped_rows: 0, items: [] },
          { id: 'future', title: 'A newer list', state: 'ok', note: '', built: null, skipped_rows: 0, items: [{ what: 'Something new', when: '', period: '', status: '', where: '', note: '' }] },
        ],
        limits: [],
      },
    })
    await openIndex(page)
    await expect(page.getByTestId('evidence-tools').locator('thead th').nth(3)).toHaveText('Freeze status')
    await expect(page.getByTestId('evidence-tools-skipped')).toHaveText('1 row in the source file could not be read and is left out.')
    await expect(page.getByTestId('evidence-ledger').locator('[data-state="not-recorded"]')).toHaveText('The ledger file is missing on this server.')
    // An id the page does not know still shows, with a plain "Status" heading and no made-up introduction.
    const future = page.getByTestId('evidence-future')
    await expect(future.getByRole('heading', { name: 'A newer list' })).toBeVisible()
    await expect(future.locator('thead th').nth(3)).toHaveText('Status')
    await expect(future.locator('p.tm-dim').first()).toHaveText('')
    await expect(future.locator('tbody tr')).toHaveText(['Something newNot recordedNot recordedNot recordedNot recorded'])
  })

  test('owner: nothing stored yet says so', async ({ page }) => {
    await look(page, 'new')
    await setup(page, 'owner', { body: { detail: 'Not Found' }, status: 404 })
    await openIndex(page)
    await expect(page$(page).locator('[data-state="empty"]')).toContainText('No evidence index is stored yet.')
    await expect(page$(page).locator('table')).toHaveCount(0)
  })

  test('owner: a server problem says so, and "Try again" loads it once the server answers', async ({ page }) => {
    await look(page, 'new')
    // The app retries a failed read once by itself, so two failures reach the error screen.
    const { reads } = await setup(page, 'owner', { failFirst: 2 })
    await openPage(page, '/trademind/evidence-index')
    await expect(page$(page)).toContainText('The server had a problem loading the evidence index. Try again in a minute.')
    await expect(page$(page).locator('table')).toHaveCount(0)
    expect(reads).toEqual([1, 2])
    await page$(page).getByRole('button', { name: 'Try again' }).click()
    await expect(rows(page, 'verdicts')).toHaveCount(2)
    expect(reads).toEqual([1, 2, 3])
  })

  test('owner: an answer the page cannot draw shows a plain message, not a blank screen', async ({ page }) => {
    await look(page, 'new')
    await setup(page, 'owner', { body: { sections: [{ id: 'verdicts', title: 'Broken', state: 'ok', items: null }], limits: [] } })
    await openPage(page, '/trademind/evidence-index')
    const crash = page.getByTestId('obs-crash')
    await expect(crash).toContainText('Evidence index')
    await expect(crash).toContainText('This page could not be drawn.')
    await expect(crash).toContainText('Nothing was changed: the Observatory only reads records.')
  })

  test('owner on the Classic look: the page opens there too', async ({ page }) => {
    await look(page, 'classic')
    await setup(page)
    await openIndex(page)
    await expect(rows(page, 'verdicts')).toHaveCount(2)
  })

  test('at 375 px the page does not scroll sideways; wide tables scroll inside their box', async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 800 })
    await look(page, 'new')
    await setup(page)
    await openIndex(page)
    await expect(rows(page, 'verdicts').first()).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    // Each table sits in its own region that scrolls sideways (and can be scrolled from the keyboard).
    await expect(page$(page).getByRole('region', { name: 'Table, scroll sideways to see more' })).toHaveCount(2)
  })

  for (const role of ['member', 'tester'] as const) {
    for (const which of ['new', 'classic'] as const) {
      test(`${role} (${which} look): the address goes to Today and nothing is asked for`, async ({ page }) => {
        await look(page, which)
        const { reads, writes } = await setup(page, role)
        await openPage(page, '/trademind/evidence-index')
        await expect(page).toHaveURL(/\/trademind$/)
        await expect(page$(page)).toHaveCount(0)
        expect(reads).toEqual([])
        expect(writes).toEqual([])
      })
    }
  }

  test('member: the Evidence menu offers Learning & trial but not the owner’s Evidence index', async ({ page }) => {
    await look(page, 'new')
    await setup(page, 'member')
    await openPage(page, '/trademind/learn')
    await expect(page.getByTestId('nav-evidence')).toBeVisible()
    await expect(page.getByRole('link', { name: 'Evidence index' })).toHaveCount(0)
  })
})
