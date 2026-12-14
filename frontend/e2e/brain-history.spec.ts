// R05-T06 Brain history view: on the Why (AI) page a person picks a past day and sees that day's STORED answer for one
// stock, from GET /brain/why/{symbol}?on=<day>; a day with nothing stored says so; "Back to today" returns to the live
// answer, which is unchanged. Desktop and phone (390 px). Fake backend only; everything here is fictional.
import type { Page } from '@playwright/test'

import { mockApi, type Role } from './support/mockApi'
import { expectFits, openNewLook, PHONE, PHONE_USE } from './support/phoneFit'
import { expect, test } from './support/test'

const STORED_DAY = '2026-12-10'
const EMPTY_DAY = '2026-12-09'

const storedDecision = {
  id: 501, run_id: 'night-10', symbol: 'INFY', kind: 'idea', word: 'WATCH',
  recommendation: { status: 'recommendation', actionable: true, reasons: [], experiment: null, validated_model: { model_name: 'e2e', model_version: 'v1', policy_code: 'p', evidence_path: 'e2e' } },
  reasons: ['Fictional stored reason from 10 Dec'], entry_low: null, entry_high: null, target: null, stop: null, qty: null,
  horizon_days: 15, confidence: 0.6, honest_score: null, evidence_text: null, downgraded_from: null, downgrade_reason: null,
  overruled_word: null, overruled_by: null, overrule_reason: null, overruled_at: null,
}

/** The fake /brain/why: a stored answer on STORED_DAY, no stored run on any other past day. Records every call. */
async function whyAnswers(page: Page, role: Role) {
  const calls: string[] = []
  // The owner's today view reads today's run trace; the shared fake backend has none, so answer an empty one.
  await page.route('**/api/v1/brain/runs/*/trace', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ trace: [] }) }),
  )
  await page.route('**/api/v1/brain/why/**', async (route) => {
    const url = new URL(route.request().url())
    calls.push(`${url.pathname.replace('/api/v1', '')}${url.search}`)
    const on = url.searchParams.get('on')
    const owner = role === 'owner'
    const body =
      on === STORED_DAY
        ? {
            run_id: 'night-10', stored_for: on, answered_as_of: '2026-12-10T21:05:00+05:30', nightly: null,
            banner: { mode: 'NORMAL', headline: null }, decision: storedDecision,
            trace: owner ? [{ step: 'risk', module_id: 'M07', status: 'ok', ms: 1, reason: 'Fictional stored risk step' }] : [],
          }
        : {
            run_id: null, stored_for: on, answered_as_of: null, nightly: null, banner: { mode: null, headline: null },
            decision: null, trace: [], note: `There is no stored brain run for ${on}.`,
          }
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })
  })
  return calls
}

const dayBox = (page: Page) => page.getByLabel("Day of the brain's answer")

for (const role of ['member', 'owner'] as const) {
  test.describe(`Brain history view, desktop, ${role}`, () => {
    test('pick a past day, see the stored answer, a day with none, then back to today', async ({ page }) => {
      await mockApi(page, { role })
      const calls = await whyAnswers(page, role)
      await openNewLook(page, '/trademind/ai/INFY')

      // Today: the live answer from today's run; no stored-answer wording, no extra brain call.
      await expect(page.getByText('AI Reasoning Details')).toBeVisible()
      await expect(page.getByText(/Stored answer for/)).toHaveCount(0)
      await expect(page.getByRole('button', { name: 'Back to today' })).toHaveCount(0)

      // A past day with a stored answer.
      await dayBox(page).fill(STORED_DAY)
      await expect(page).toHaveURL(new RegExp(`/trademind/ai/INFY\\?on=${STORED_DAY}$`))
      await expect(page.getByText('Stored answer for Thu, 10 Dec 2026')).toBeVisible()
      await expect(page.getByText('Fictional stored reason from 10 Dec').first()).toBeVisible()
      await expect(page.getByText(/On Thu, 10 Dec 2026, TradeMind recommended/)).toBeVisible()
      await expect(page.getByText(/Answer as of now/)).toHaveCount(0)
      // The trace stays owner-only, exactly as today.
      await expect(page.getByText('How the brain worked through this run')).toHaveCount(role === 'owner' ? 1 : 0)

      // A past day with nothing stored.
      await dayBox(page).fill(EMPTY_DAY)
      await expect(page.getByText('No stored answer for INFY on Wed, 9 Dec 2026.')).toBeVisible()
      await expect(page.getByText(`There is no stored brain run for ${EMPTY_DAY}.`)).toBeVisible()

      // Back to today: the live page again, address without a day.
      await page.getByRole('button', { name: 'Back to today' }).click()
      await expect(page).toHaveURL(/\/trademind\/ai\/INFY$/)
      await expect(page.getByText('AI Reasoning Details')).toBeVisible()
      await expect(page.getByText(/Stored answer for|No stored answer/)).toHaveCount(0)

      // Only stored reads were asked for: INFY is in today's run, so today never starts a live brain run.
      expect(calls).toEqual([`/brain/why/INFY?on=${STORED_DAY}`, `/brain/why/INFY?on=${EMPTY_DAY}`])
    })

    test('a future day in the address shows today, never a stored read', async ({ page }) => {
      await mockApi(page, { role })
      const calls = await whyAnswers(page, role)
      await openNewLook(page, '/trademind/ai/INFY?on=2999-01-01')
      await expect(page.getByText('AI Reasoning Details')).toBeVisible()
      await expect(page.getByText(/Stored answer for/)).toHaveCount(0)
      expect(calls).toEqual([])
    })
  })
}

test.describe('Brain history view, phone 390 px, member', () => {
  test.use(PHONE_USE)

  const boxFits = async (page: Page) => {
    const box = await dayBox(page).boundingBox()
    expect(box, 'the day box is on screen').not.toBeNull()
    expect(box!.x).toBeGreaterThanOrEqual(0)
    expect(box!.x + box!.width).toBeLessThanOrEqual(PHONE.width)
    expect(box!.height, 'the day box is big enough to tap').toBeGreaterThanOrEqual(40)
  }

  test('today, a stored answer and a day with none all fit the screen', async ({ page }) => {
    await mockApi(page, { role: 'member' })
    await whyAnswers(page, 'member')

    await openNewLook(page, '/trademind/ai/INFY')
    await expect(page.getByText('AI Reasoning Details')).toBeVisible()
    await boxFits(page)
    await expectFits(page, 'Why (AI), today')

    await dayBox(page).fill(STORED_DAY)
    await expect(page.getByText('Stored answer for Thu, 10 Dec 2026')).toBeVisible()
    await boxFits(page)
    await expectFits(page, 'Why (AI), stored day')
    const back = page.getByRole('button', { name: 'Back to today' })
    await expect(back).toBeInViewport()

    await dayBox(page).fill(EMPTY_DAY)
    await expect(page.getByText('No stored answer for INFY on Wed, 9 Dec 2026.')).toBeVisible()
    await boxFits(page)
    await expectFits(page, 'Why (AI), no stored answer')

    await back.tap()
    await expect(page).toHaveURL(/\/trademind\/ai\/INFY$/)
    await expect(page.getByText(/Stored answer for|No stored answer/)).toHaveCount(0)
  })
})
