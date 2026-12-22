// Admin > Invites (/trademind/invites, owner only), in a real browser on the New look: people who asked for a place in
// the trial. Approve makes a one-time sign-up link the owner sends by hand (nothing is emailed); Reject refuses a
// request; Withdraw stops an approved link nobody used; New link replaces a lost one. Every action asks first and
// keeps the dialog open with the server's words if it is refused. Fake backend only: the list remembers each answer
// so the table can be seen to change. Names and emails are fictional.
import type { Page } from '@playwright/test'

import type { InviteDecision, InviteRequestRow } from '../src/trademind/invites'
import { mockApi, type Role } from './support/mockApi'
import { expect, openPage, test } from './support/test'

const json = (body: unknown, status = 200) => ({ status, contentType: 'application/json', body: JSON.stringify(body) })

const base = {
  phone: null, decided_at: null, decided_by: null, note: null, used: false, used_at: null, has_account: false,
} satisfies Partial<InviteRequestRow>

const ROWS: InviteRequestRow[] = [
  { ...base, id: 1, name: 'Asha Test', email: 'asha@example.test', phone: '+91 90000 00001', experience: 'every_week', language: 'telugu', status: 'pending', created_at: '2026-12-20T04:30:00Z' },
  { ...base, id: 2, name: 'Bala Test', email: 'bala@example.test', experience: 'just_starting', language: 'english', status: 'pending', created_at: '2026-12-21T09:00:00Z' },
  { ...base, id: 3, name: 'Ravi Test', email: 'ravi@example.test', experience: 'now_and_then', language: 'english', status: 'approved', created_at: '2026-12-18T05:00:00Z', decided_at: '2026-12-19T06:30:00Z', decided_by: 'owner', note: 'friend of Vijay' },
  { ...base, id: 4, name: 'Meena Test', email: 'meena@example.test', experience: 'every_week', language: 'english', status: 'approved', used: true, used_at: '2026-12-20T07:00:00Z', created_at: '2026-12-17T05:00:00Z', decided_at: '2026-12-17T08:00:00Z', decided_by: 'owner' },
  { ...base, id: 5, name: 'Kiran Test', email: 'kiran@example.test', experience: 'some_new_value', language: 'hindi', status: 'rejected', has_account: true, created_at: '2026-12-16T05:00:00Z', decided_at: '2026-12-16T09:00:00Z', decided_by: 'owner' },
]

type Opts = { rows?: InviteRequestRow[]; listFails?: boolean; refuse?: string }
type Call = { path: string; body: unknown }

/** GET /admin/invites from a list that remembers every answer; the three actions record what they were sent. */
async function setup(page: Page, role: Role = 'owner', o: Opts = {}) {
  await mockApi(page, { role })
  let rows = structuredClone(o.rows ?? ROWS)
  const calls: Call[] = []
  const reads: string[] = []
  let codes = 0
  await page.route(
    (u) => u.pathname.startsWith('/api/v1/admin/invites'),
    (r) => {
      const req = r.request()
      const path = new URL(req.url()).pathname.replace('/api/v1', '')
      if (req.method() === 'GET' && path === '/admin/invites') {
        reads.push(path)
        return o.listFails ? r.fulfill(json({ detail: 'boom' }, 500)) : r.fulfill(json(rows))
      }
      const m = path.match(/^\/admin\/invites\/(\d+)\/(approve|reject|new-code)$/)
      if (req.method() !== 'POST' || !m) return r.fulfill(json({ detail: 'unexpected' }, 404))
      calls.push({ path, body: req.postDataJSON() })
      if (o.refuse) return r.fulfill(json({ detail: o.refuse }, 409))
      const id = Number(m[1])
      const now = '2026-12-22T06:00:00Z'
      rows = rows.map((x) =>
        x.id !== id ? x
          : m[2] === 'reject' ? { ...x, status: 'rejected', decided_at: now, decided_by: 'owner', note: (req.postDataJSON() as { note: string | null }).note }
          : m[2] === 'approve' ? { ...x, status: 'approved', decided_at: now, decided_by: 'owner', note: (req.postDataJSON() as { note: string | null }).note }
          : x,
      )
      const row = rows.find((x) => x.id === id)!
      if (m[2] === 'reject') return r.fulfill(json(row))
      codes += 1
      const code = `TEST-CODE-${codes}`
      const decision: InviteDecision = { ...row, invite_code: code, signup_path: `/signup?invite=${code}&email=${encodeURIComponent(row.email)}` }
      return r.fulfill(json(decision))
    },
  )
  return { calls, reads }
}

/** Replace the clipboard so the copied text can be read back (or so copying fails). */
async function fakeClipboard(page: Page, fails = false) {
  await page.addInitScript((f) => {
    const w = window as unknown as { __copied: string[] }
    w.__copied = []
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: (t: string) => (f ? Promise.reject(new Error('no clipboard')) : (w.__copied.push(t), Promise.resolve())) },
    })
  }, fails)
}
const copied = (page: Page) => page.evaluate(() => (window as unknown as { __copied: string[] }).__copied)

const table = (page: Page) => page.getByTestId('invites-table')
const row = (page: Page, name: string) => table(page).locator('tbody tr').filter({ hasText: name })
const dialog = (page: Page) => page.getByRole('dialog')
const linkCard = (page: Page) => page.locator('.tm-card').filter({ has: page.getByTestId('invite-link') })

async function openInvites(page: Page) {
  await openPage(page, '/trademind/invites')
  await expect(page.getByRole('heading', { level: 1, name: 'Invites' })).toBeVisible()
}

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('tm-look', 'new'))
})

test.describe('Admin > Invites', () => {
  test('owner: every request shows who, what they trade, language, when, where it stands and only the actions that fit', async ({ page }) => {
    const { calls } = await setup(page)
    await openInvites(page)
    await expect(page.getByText('Only approved people can make an account; sign-up stays closed to everyone else.')).toBeVisible()
    await expect(page.getByRole('heading', { name: '5 requests' })).toBeVisible()
    await expect(page.getByText('2 waiting for your answer.')).toBeVisible()
    await expect(table(page).locator('thead th')).toHaveText(['Person', 'Trades', 'Language', 'Asked', 'Where it stands', ''])

    // Waiting: name, email · phone, plain labels, IST time; Approve and Reject only.
    const asha = row(page, 'Asha Test')
    await expect(asha).toContainText('asha@example.test · +91 90000 00001')
    await expect(asha.locator('td').nth(1)).toHaveText('Every week')
    await expect(asha.locator('td').nth(2)).toHaveText('Telugu')
    await expect(asha.locator('td').nth(3)).toHaveText(/^20 Dec 2026, 10:00\s?am$/i)
    await expect(asha.locator('.tm-tag')).toHaveText('Waiting')
    await expect(asha.locator('.tm-tag')).toHaveClass(/tm-tag-amber/)
    await expect(asha.getByRole('button')).toHaveText(['Approve', 'Reject'])

    // Approved, link not used: who decided, when, the note; New link and Withdraw only.
    const ravi = row(page, 'Ravi Test')
    await expect(ravi.locator('.tm-tag')).toHaveText('Approved, not used yet')
    await expect(ravi.locator('.tm-tag')).toHaveClass(/tm-tag-blue/)
    await expect(ravi).toContainText(/by owner, 19 Dec 2026, 12:00\s?pm · friend of Vijay/i)
    await expect(ravi.getByRole('button')).toHaveText(['New link', 'Withdraw'])

    // Account made: nothing left to do.
    const meena = row(page, 'Meena Test')
    await expect(meena.locator('.tm-tag')).toHaveText('Account made')
    await expect(meena.locator('.tm-tag')).toHaveClass(/tm-tag-green/)
    await expect(meena.getByRole('button')).toHaveCount(0)

    // Rejected, already has an account; unknown labels are shown as sent, not hidden.
    const kiran = row(page, 'Kiran Test')
    await expect(kiran.locator('.tm-tag')).toHaveText('Rejected')
    await expect(kiran.locator('.tm-tag')).toHaveClass(/tm-tag-red/)
    await expect(kiran).toContainText('Already has an account')
    await expect(kiran.locator('td').nth(1)).toHaveText('some_new_value')
    await expect(kiran.locator('td').nth(2)).toHaveText('hindi')
    await expect(kiran.getByRole('button')).toHaveCount(0)

    // Looking changes nothing.
    expect(calls).toEqual([])
  })

  test('owner: approving asks first, sends the note, shows the one-time link once to copy, and the row moves on', async ({ page }) => {
    await fakeClipboard(page)
    const { calls } = await setup(page)
    await openInvites(page)
    await row(page, 'Asha Test').getByRole('button', { name: 'Approve' }).click()

    const d = dialog(page)
    await expect(d).toHaveAccessibleName('Approve Asha Test?')
    await expect(d).toContainText('This makes a one-time sign-up link for asha@example.test. You send it to them yourself.')
    await expect(d).toContainText('paper money only, no Admin, no real account.')
    await d.getByPlaceholder('For example: friend of Vijay').fill('  met at the meetup  ')
    await d.getByRole('button', { name: 'Approve' }).click()
    await expect(d).toHaveCount(0)
    expect(calls).toEqual([{ path: '/admin/invites/1/approve', body: { note: 'met at the meetup' } }])

    const card = linkCard(page)
    await expect(card.getByRole('heading', { name: 'Sign-up link for Asha Test' })).toBeVisible()
    await expect(card).toContainText('Shown once. Send it to them yourself: nothing is emailed automatically.')
    await expect(card).toContainText('It works once, only with asha@example.test.')
    const origin = new URL(page.url()).origin
    const url = `${origin}/signup?invite=TEST-CODE-1&email=asha%40example.test`
    await expect(page.getByTestId('invite-link')).toHaveValue(url)
    await card.getByRole('button', { name: 'Copy link' }).click()
    await expect(card.getByRole('button', { name: 'Copied' })).toBeVisible()
    expect(await copied(page)).toEqual([url])

    // The list is read again: Asha is approved, one person left waiting.
    await expect(row(page, 'Asha Test').locator('.tm-tag')).toHaveText('Approved, not used yet')
    await expect(row(page, 'Asha Test')).toContainText('met at the meetup')
    await expect(row(page, 'Asha Test').getByRole('button')).toHaveText(['New link', 'Withdraw'])
    await expect(page.getByText('1 waiting for your answer.')).toBeVisible()

    await card.getByRole('button', { name: 'Done' }).click()
    await expect(page.getByTestId('invite-link')).toHaveCount(0)
  })

  test('owner: rejecting a request warns in red that nothing is sent, and an empty note is sent as none', async ({ page }) => {
    const { calls } = await setup(page)
    await openInvites(page)
    await row(page, 'Bala Test').getByRole('button', { name: 'Reject' }).click()
    const d = dialog(page)
    await expect(d).toHaveAccessibleName('Reject Bala Test?')
    await expect(d).toContainText('Nothing is sent to them. They can ask again later.')
    await expect(d.getByRole('button', { name: 'Reject' })).toHaveClass(/tm-btn-danger/)
    await d.getByRole('button', { name: 'Reject' }).click()
    await expect(d).toHaveCount(0)
    expect(calls).toEqual([{ path: '/admin/invites/2/reject', body: { note: null } }])
    await expect(row(page, 'Bala Test').locator('.tm-tag')).toHaveText('Rejected')
    await expect(row(page, 'Bala Test').getByRole('button')).toHaveCount(0)
    await expect(page.getByTestId('invite-link')).toHaveCount(0)
  })

  test('owner: withdrawing an unused approved link says it stops working', async ({ page }) => {
    const { calls } = await setup(page)
    await openInvites(page)
    await row(page, 'Ravi Test').getByRole('button', { name: 'Withdraw' }).click()
    const d = dialog(page)
    await expect(d).toHaveAccessibleName("Withdraw Ravi Test's invite?")
    await expect(d).toContainText('Their sign-up link stops working. Nothing is sent to them.')
    await d.getByRole('textbox').fill('changed my mind')
    await d.getByRole('button', { name: 'Withdraw' }).click()
    expect(calls).toEqual([{ path: '/admin/invites/3/reject', body: { note: 'changed my mind' } }])
    await expect(row(page, 'Ravi Test').locator('.tm-tag')).toHaveText('Rejected')
  })

  test('owner: a new link replaces a lost one and is shown once; if copying fails the button does not claim it worked', async ({ page }) => {
    await fakeClipboard(page, true)
    const { calls } = await setup(page)
    await openInvites(page)
    await row(page, 'Ravi Test').getByRole('button', { name: 'New link' }).click()
    const d = dialog(page)
    await expect(d).toHaveAccessibleName('New link for Ravi Test?')
    await expect(d).toContainText('The old link stops working and a new one is shown once.')
    await expect(d.getByRole('textbox')).toHaveCount(0)
    await d.getByRole('button', { name: 'Make a new link' }).click()
    expect(calls).toEqual([{ path: '/admin/invites/3/new-code', body: {} }])
    await expect(page.getByTestId('invite-link')).toHaveValue(/\/signup\?invite=TEST-CODE-1&email=ravi%40example\.test$/)
    await linkCard(page).getByRole('button', { name: 'Copy link' }).click()
    await expect(linkCard(page).getByRole('button', { name: 'Copy link' })).toBeVisible()
    await expect(linkCard(page).getByRole('button', { name: 'Copied' })).toHaveCount(0)
  })

  test('owner: Cancel, Escape and a click outside the dialog send nothing', async ({ page }) => {
    const { calls } = await setup(page)
    await openInvites(page)
    const approve = row(page, 'Asha Test').getByRole('button', { name: 'Approve' })
    await approve.click()
    await dialog(page).getByRole('button', { name: 'Cancel' }).click()
    await expect(dialog(page)).toHaveCount(0)
    await approve.click()
    await page.keyboard.press('Escape')
    await expect(dialog(page)).toHaveCount(0)
    await row(page, 'Asha Test').getByRole('button', { name: 'Reject' }).click()
    await page.locator('.tm-dialog-backdrop').click({ position: { x: 5, y: 5 } })
    await expect(dialog(page)).toHaveCount(0)
    expect(calls).toEqual([])
    await expect(row(page, 'Asha Test').locator('.tm-tag')).toHaveText('Waiting')
  })

  test("owner: a refused answer keeps the dialog open with the server's words and shows no link", async ({ page }) => {
    const { calls } = await setup(page, 'owner', { refuse: 'This request was already answered.' })
    await openInvites(page)
    await row(page, 'Asha Test').getByRole('button', { name: 'Approve' }).click()
    await dialog(page).getByRole('button', { name: 'Approve' }).click()
    await expect(dialog(page)).toContainText('This request was already answered.')
    await expect(dialog(page)).toBeVisible()
    expect(calls).toHaveLength(1)
    await expect(page.getByTestId('invite-link')).toHaveCount(0)
    await expect(row(page, 'Asha Test').locator('.tm-tag')).toHaveText('Waiting')
  })

  test('owner: no requests, one request, and a failed list each read plainly', async ({ page }) => {
    await setup(page, 'owner', { rows: [] })
    await openInvites(page)
    await expect(page.getByRole('heading', { name: '0 requests' })).toBeVisible()
    await expect(page.getByText('Nobody is waiting for an answer.')).toBeVisible()
    await expect(page.getByText('Nobody has asked yet. The front page has an “Ask for an invite” form.')).toBeVisible()
    await expect(table(page)).toHaveCount(0)

    await page.unrouteAll({ behavior: 'ignoreErrors' })
    await setup(page, 'owner', { rows: ROWS.filter((x) => x.id === 4) })
    await openInvites(page)
    await expect(page.getByRole('heading', { name: '1 request', exact: true })).toBeVisible()
    await expect(page.getByText('Nobody is waiting for an answer.')).toBeVisible()

    await page.unrouteAll({ behavior: 'ignoreErrors' })
    await setup(page, 'owner', { listFails: true })
    await openInvites(page)
    await expect(page.getByText('Could not load the invite requests. Try again shortly.')).toBeVisible()
    await expect(table(page)).toHaveCount(0)
  })

  test('at 375 px the page does not scroll sideways; the table scrolls inside its own box', async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 800 })
    await setup(page)
    await openInvites(page)
    await expect(table(page)).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    await expect(page.getByRole('region', { name: 'Table, scroll sideways to see more' })).toBeVisible()
  })

  test('member: Invites is owner only; it goes to Today and reads no requests', async ({ page }) => {
    const { reads, calls } = await setup(page, 'member')
    await openPage(page, '/trademind/invites')
    await expect(page).toHaveURL(/\/trademind$/)
    await expect(page.getByRole('heading', { level: 1, name: 'Invites' })).toHaveCount(0)
    expect(reads).toEqual([])
    expect(calls).toEqual([])
  })
})
