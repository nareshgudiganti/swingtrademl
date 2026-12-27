// The owner's explainer (TM-064), in a real browser with a fake backend and fictional answers. That the server refuses
// everyone but the owner, and keeps no question, is covered by backend/tests/test_assistant_ask.py.
import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'

import type { ExplainerAnswer } from '../src/trademind/explainerTypes'
import { mockApi, type Role } from './support/mockApi'
import { expectFits, PHONE } from './support/phoneFit'
import { expect, openPage, test } from './support/test'

const json = (body: unknown, status = 200) => ({ status, contentType: 'application/json', body: JSON.stringify(body) })
const PATH = '/trademind/explainer'
const QUESTION = 'What does WATCH mean?'
const ANSWER: ExplainerAnswer = {
  status: 'answered',
  kind: 'term',
  answer: 'Demo meaning.',
  sentences: [{ text: 'Demo meaning.', source: 'glossary:WATCH' }],
  sources: [{ id: 'glossary:WATCH', label: 'Demo glossary: WATCH', as_of: null }],
  as_of: null,
  note: null,
  disclaimer: 'Demo disclaimer.',
}
const REFUSED: ExplainerAnswer = { ...ANSWER, status: 'refused', kind: 'R1', answer: 'Demo refusal.', sentences: [], sources: [] }

async function setup(page: Page, o: { on?: boolean; role?: Role; reply?: unknown; status?: number } = {}) {
  const role = o.role ?? 'owner'
  await mockApi(page, { role })
  const writes: { path: string; body: unknown }[] = []
  page.on('request', (r) => {
    if (r.url().includes('/api/v1/') && r.method() !== 'GET') writes.push({ path: new URL(r.url()).pathname, body: r.postDataJSON() })
  })
  await page.route((u) => u.pathname === '/api/v1/me/capabilities', (r) =>
    r.fulfill(json({ plan: 'owner', unrestricted: role === 'owner', previewing: false, capabilities: { 'trademind.view': { allowed: true, reason: null }, 'assistant.ask': { allowed: o.on ?? true, reason: null } } })))
  await page.route((u) => u.pathname === '/api/v1/assistant/ask', (r) => r.fulfill(json(o.reply ?? ANSWER, o.status ?? 200)))
  await page.route((u) => u.pathname === '/api/v1/assistant/feedback', (r) => r.fulfill(json({ counted: true })))
  return writes
}
const look = (page: Page, which: 'new' | 'classic') => page.addInitScript((l) => localStorage.setItem('tm-look', l), which)
const screen = (page: Page) => page.getByTestId('explainer')

async function ask(page: Page, question = QUESTION) {
  await page.getByLabel('Your question').fill(question)
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
}

for (const which of ['new', 'classic'] as const) {
  test(`${which} look: ask, read the answer with its source, and say it helped`, async ({ page }) => {
    await look(page, which)
    const writes = await setup(page)
    await openPage(page, PATH)
    await expect(page.getByTestId('subnav').getByRole('link', { name: 'Explainer' })).toHaveClass(/active/)
    await expect(page.getByRole('button', { name: 'Ask', exact: true })).toBeDisabled()
    await ask(page)
    // The mouse still rests on the button: it keeps its fill.
    await expect(page.getByRole('button', { name: 'Ask', exact: true })).toHaveCSS('background-color', 'rgb(34, 82, 214)')
    await expect(screen(page)).toContainText('Demo meaning.')
    await expect(screen(page).getByRole('listitem')).toHaveText('Demo glossary: WATCH')
    await page.getByRole('button', { name: 'Helpful', exact: true }).click()
    await expect(screen(page)).toContainText('Only a count was kept.')
    // The only two calls that send anything; the rating carries no question or answer.
    expect(writes).toEqual([
      { path: '/api/v1/assistant/ask', body: { question: QUESTION } },
      { path: '/api/v1/assistant/feedback', body: { helpful: true } },
    ])
    // The question is not in the address or in the browser's storage.
    expect(page.url()).not.toContain('WATCH')
    expect(await page.evaluate(() => JSON.stringify({ ...localStorage, ...sessionStorage }))).not.toContain('WATCH')
    // Nothing on the screen buys, sells, approves or switches anything.
    const buttons = await screen(page).getByRole('button').allTextContents()
    expect(buttons.filter((b) => /buy|sell|order|approve|switch|alert/i.test(b))).toEqual([])
    await expect(screen(page).getByRole('link')).toHaveCount(0)
  })
}

test('an example fills the box and sends nothing', async ({ page }) => {
  const writes = await setup(page)
  await openPage(page, PATH)
  await page.getByRole('button', { name: QUESTION }).click()
  await expect(page.getByLabel('Your question')).toHaveValue(QUESTION)
  expect(writes).toEqual([])
})

test('a refusal is shown as worded by the server, and a failure in fixed words', async ({ page }) => {
  await setup(page, { reply: REFUSED })
  await openPage(page, PATH)
  await ask(page, 'Should I buy INFY?')
  await expect(screen(page)).toContainText('Demo refusal.')
  await page.route((u) => u.pathname === '/api/v1/assistant/ask', (r) => r.fulfill(json({ detail: 'SERVER TEXT' }, 500)))
  await ask(page)
  await expect(page.getByTestId('explainer-error')).toContainText('could not be answered right now')
  await expect(screen(page)).not.toContainText('SERVER TEXT')
  await expect(screen(page)).not.toContainText('Demo refusal.')
})

test('switched off: no tab, and the address shows only that it is off', async ({ page }) => {
  await setup(page, { on: false })
  await openPage(page, PATH)
  await expect(page.getByTestId('explainer-off')).toBeVisible()
  await expect(page.getByLabel('Your question')).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'Explainer' })).toHaveCount(0)
})

test('a member never reaches it, even while it is on', async ({ page }) => {
  await setup(page, { role: 'member' })
  await openPage(page, PATH)
  await expect(page).toHaveURL(/\/trademind$/)
  await expect(screen(page)).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'Explainer' })).toHaveCount(0)
})

for (const which of ['new', 'classic'] as const) {
  test(`${which} look: a phone fits the page, and the accessibility check finds nothing serious`, async ({ page }) => {
    await page.setViewportSize(PHONE)
    await look(page, which)
    await setup(page)
    await openPage(page, PATH)
    await ask(page)
    await expect(screen(page)).toContainText('Demo meaning.')
    await expectFits(page, 'Explainer')
    const { violations } = await new AxeBuilder({ page }).include('[data-testid="explainer"]').analyze()
    // The same bar as a11y.spec.ts: serious and critical problems fail.
    const serious = violations.filter((v) => v.impact === 'serious' || v.impact === 'critical')
    expect(serious.map((v) => `${v.id}: ${v.nodes.map((n) => n.html).join(' | ')}`)).toEqual([])
  })
}
