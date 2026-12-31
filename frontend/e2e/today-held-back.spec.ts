// Release flow 4 (docs/ai/ops RC acceptance pack): Today's "held back" line and the daily brief, in a real browser.
//
// When the brain found ideas worth buying but the safety limits held every one back, the owner's Today says so in one
// line built from GET /brain/blocked-ideas (the server's own sentence, shown as sent), with a "See why" breakdown. If
// that read fails, the older line worked out from the run itself shows instead. A member's run never carries the
// owner's limit reasons, so a member sees none of it and never asks for blocked ideas. Fake backend only.
import type { Page } from '@playwright/test'

import type { BlockedIdeasSummary, BrainDecision, BrainRun } from '../src/api/types'
import latestRun from './fixtures/brain-latest-run.json' with { type: 'json' }
import { mockApi } from './support/mockApi'
import { expect, openPage, test } from './support/test'

const RUN_DAY = '2026-10-16' // the IST day of the fixture run's as_of
const ROOM = 'Needs about ₹5,000 of room under the cap (today ₹3,000).'
const SLOTS = 'A position slot would need to free up (today every slot is in use).'

const baseRun = latestRun as unknown as BrainRun

/** The fixture run with its two TRADE-worthy ideas (INFY, HDFCBANK) held back, shaped as the server sends it. */
function heldBackRun(asSeenBy: 'owner' | 'member'): BrainRun {
  const held = (d: BrainDecision): BrainDecision =>
    asSeenBy === 'owner'
      ? {
          ...d,
          word: 'WATCH',
          downgraded_from: 'TRADE',
          downgrade_reason: 'the risk check said no: not enough room under the cap.',
          why_not: [{ kind: 'risk_no_room', text: 'The account had no room for a new buy.', detail: null }],
        }
      : // To a member the server replaces the risk check's words with one number-free line (never risk_no_room).
        {
          ...d,
          word: 'WATCH',
          downgraded_from: 'TRADE',
          downgrade_reason: 'The risk gate did not approve this trade.',
          reasons: ['The risk gate did not approve this trade.'],
          why_not: [{ kind: 'risk_not_approved', text: 'The brain did not approve a new buy today.', detail: null }],
        }
  return {
    ...baseRun,
    decisions: baseRun.decisions.map((d) => (d.symbol === 'INFY' || d.symbol === 'HDFCBANK' ? held(d) : d)),
  }
}

function summary(byRule: Record<string, number>): BlockedIdeasSummary {
  const total = Object.values(byRule).reduce((a, b) => a + b, 0)
  return {
    book: 'paper',
    blocked_total: total,
    by_rule: byRule,
    example_by_rule: { min_position: ROOM, slots_full: SLOTS },
    days: [{ day: RUN_DAY, blocked: total, by_rule: byRule }],
  }
}

/** Serve this run as the latest one, and record every blocked-ideas request. Registered after mockApi, so these win. */
async function serve(page: Page, run: BrainRun, blocked: { status: number; json: unknown }) {
  const blockedCalls: string[] = []
  await page.route(
    (u) => u.pathname === '/api/v1/brain/runs/latest',
    (r) => r.fulfill({ json: run }),
  )
  await page.route(
    (u) => u.pathname === '/api/v1/brain/blocked-ideas',
    (r) => {
      blockedCalls.push(r.request().url())
      return r.fulfill({ status: blocked.status, json: blocked.json })
    },
  )
  return blockedCalls
}

// Users only ever get the New look; this test build also switches Classic on (playwright.config.ts), so check both.
const LOOKS = ['new', 'classic'] as const
type Look = (typeof LOOKS)[number]

async function useLook(page: Page, look: Look) {
  await page.addInitScript((l) => localStorage.setItem('tm-look', l), look)
}

/** The New look's one-sentence answer at the top of Today (the Classic look has no headline). */
async function expectNoTradesHeadline(page: Page, look: Look) {
  if (look === 'new') await expect(page.getByTestId('today-headline')).toContainText('No new trades today.')
}

for (const look of LOOKS) test.describe(`Today, ${look} look: every idea held back by the safety limits (flow 4)`, () => {
  test.beforeEach(async ({ page }) => useLook(page, look))

  test('owner, one reason: the line carries the server sentence, and See why lists it', async ({ page }) => {
    await mockApi(page)
    await serve(page, heldBackRun('owner'), { status: 200, json: summary({ min_position: 2 }) })
    await openPage(page, '/trademind')

    await expectNoTradesHeadline(page, look)
    const why = page.getByTestId('why-no-ideas')
    await expect(why).toContainText(
      `No new ideas today: every idea was held back by a safety limit. What would change that: ${ROOM}`,
    )
    await why.getByText('See why').click()
    await expect(page.getByTestId('why-no-ideas-details')).toContainText(`2 of 2: ${ROOM}`)

    const brief = page.getByTestId('daily-brief')
    await expect(brief).toContainText('The Brain looked at 3 ideas: 0 are worth buying today, and 2 ideas were held back by safety limits.')
    await expect(brief).toContainText('Market mood at the last nightly Brain decision (16 Oct 2026, 6:00 pm IST): normal.')
  })

  test('owner, mixed reasons: the most common one with its count, and both sentences under See why', async ({ page }) => {
    await mockApi(page)
    await serve(page, heldBackRun('owner'), { status: 200, json: summary({ min_position: 1, slots_full: 1 }) })
    await openPage(page, '/trademind')

    const why = page.getByTestId('why-no-ideas')
    await expect(why).toContainText('No new ideas today: every idea was held back by safety limits. Most common (1 of 2)')
    await why.getByText('See why').click()
    const details = page.getByTestId('why-no-ideas-details')
    await expect(details).toContainText(`1 of 2: ${ROOM}`)
    await expect(details).toContainText(`1 of 2: ${SLOTS}`)
  })

  test('owner, the blocked-ideas read fails: the older line from the run shows instead, never a blank', async ({ page }) => {
    await mockApi(page)
    const calls = await serve(page, heldBackRun('owner'), { status: 500, json: { detail: 'Server error' } })
    await openPage(page, '/trademind')

    const blocked = page.getByTestId('blocked-by-limits')
    await expect(blocked).toContainText(
      'The brain found 2 ideas worth trading today, but all 2 were blocked by safety limits. No new trades.',
    )
    await expect(blocked).toContainText('Most common reason (2 of 2): not enough room under the cap.')
    await expect(page.getByTestId('why-no-ideas')).toHaveCount(0)
    expect(calls.length).toBeGreaterThan(0)
  })

  test('member: no held-back line, no daily brief, and no blocked-ideas request', async ({ page }) => {
    await mockApi(page, { role: 'member' })
    const calls = await serve(page, heldBackRun('member'), { status: 403, json: { detail: 'Owner only.' } })
    await openPage(page, '/trademind')

    await expectNoTradesHeadline(page, look)
    await expect(page.getByTestId('blocked-by-limits')).toHaveCount(0)
    await expect(page.getByTestId('why-no-ideas')).toHaveCount(0)
    await expect(page.getByTestId('daily-brief')).toHaveCount(0)
    expect(calls).toEqual([])
  })
})
