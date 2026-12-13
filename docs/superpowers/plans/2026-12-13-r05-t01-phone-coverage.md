# R05-T01 Phone Coverage Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every member screen passes the phone "fits" check at 390 px, the list-heavy member TradeMind pages pass it
with full-size fictional data, and any layout that fails is fixed.

**Architecture:** The existing fit rule moves to `e2e/support/phoneFit.ts`. Three test files use it: the existing sweep
(plus a new member block), a full-size data spec, and a classic-member spec. Fixes go in each failing page's own CSS or markup.

**Tech Stack:** Playwright 1.65 (Chromium), React/Vite, TypeScript; fake backend `e2e/support/mockApi.ts`.

**Spec:** `docs/superpowers/specs/2026-12-13-r05-t01-phone-coverage-design.md`

## Global Constraints

- Branch `test/r05-t01-phone-coverage`, one PR, title starts `R05-T01:`. Merge `main` in to update; never force-push.
- Phone viewport `{ width: 390, height: 844 }`, `isMobile: true`, `hasTouch: true`. New look only for new tests (`localStorage tm-look = 'new'`).
- Do not edit `e2e/support/mockApi.ts`. Overrides are `page.route` calls added **after** `mockApi()` (a later route wins).
- Fictional data only: symbols `FICTO…`, names with `Fictional`; at least one name of 40+ characters with no spaces.
- No Prettier on existing files. `npx tsc --noEmit -p .` clean. `npx vitest run <file>` for any changed page with a unit test.
- Fixes never hide content: wide tables get their own `overflow-x: auto` wrapper; long names wrap (`overflow-wrap: anywhere`) or truncate with the full name in `title`.
- No backend, API, trading, sizing or risk change. No change to page wording.

## Review Focus

1. **Redirect or error passes as "fits".** A member page that redirects to Today or shows "Could not load" fits trivially. Every test asserts the real page rendered (Tasks 2–4) and that `mockApi`'s `unmocked` list holds no path the page needs.
2. **A long name with no spaces.** `FICTOLONGNAMEWITHNOSPACESFORPHONEWIDTH001` can't wrap at a space; the full-size data includes it (Task 3).
3. **Large rupee values.** Crore amounts (`₹12,34,56,789.00`) widen table cells; Portfolio and Bot positions data include them (Task 3).
4. **Linux text is wider than Windows.** A pass by 1–2 px here can fail in CI. Fixes leave visible room. CI `e2e` must be green before review (Task 6).
5. **Classic member account that can't open a screen.** If the plan override doesn't open a classic screen, the app redirects and the check is empty. Task 4 asserts the URL stayed on the screen.

---

### Task 1: Shared fit helper

**Files:**
- Create: `frontend/e2e/support/phoneFit.ts`
- Modify: `frontend/e2e/phone-width-sweep.spec.ts`

**Interfaces:**
- Produces: `export const PHONE = { width: 390, height: 844 } as const`; `export const PHONE_USE = { viewport: PHONE, isMobile: true, hasTouch: true }`;
  `export async function cutOff(page: Page): Promise<string[]>` (body moved unchanged);
  `export async function expectFits(page: Page, label: string): Promise<void>` (scrollWidth ≤ 390 and `cutOff` empty, same messages as today);
  `export async function openNewLook(page: Page, path: string): Promise<void>` (sets `tm-look = 'new'`, goes, waits `networkidle` + 400 ms, as the sweep does today).

- [ ] **Step 1:** Move `cutOff` and the width constant into `phoneFit.ts`; add `PHONE_USE`, `expectFits`, `openNewLook`. The sweep imports them; its loop behaviour is unchanged.
- [ ] **Step 2:** Run `npx playwright test e2e/phone-width-sweep.spec.ts` → expected **16 passed** (same as 13 Dec).
- [ ] **Step 3:** `npx tsc --noEmit -p .` clean (check `e2e/tsconfig.json` too: `npx tsc --noEmit -p e2e`).
- [ ] **Step 4:** Commit `R05-T01: move the phone fit rule into a shared helper`.

### Task 2: Member TradeMind pages missing from the sweep

**Files:** Modify `frontend/e2e/phone-width-sweep.spec.ts` (new `describe` block only).

**Interfaces:** Consumes `PHONE_USE`, `openNewLook`, `expectFits` from Task 1.

- [ ] **Step 1: Write the tests.** `test.describe('phone width, member pages, new look')`, `mockApi(page, { role: 'member' })`. One test per page, named `<Page> fits 390 px (member)`:

| Page | Path | Rendered check (exists only on that page) |
|---|---|---|
| Market | `/trademind/market` | its page heading |
| Picks | `/trademind/dashboard` | the pick list |
| Learn | `/trademind/learn` | its page heading |
| Account | `/trademind/account` | its page heading |
| Why (AI) | `/trademind/ai` | its page heading |
| Why (AI), one stock | `/trademind/ai/INFY` | the stock symbol |

  Each test: `expect(page).toHaveURL(path)`, the rendered check, then `expectFits`. Pick the rendered check by reading the page component.
- [ ] **Step 2:** Run `npx playwright test e2e/phone-width-sweep.spec.ts -g "member"`. Record failures for Task 5; a failure because the page did not render (not because of width) is fixed in the test (missing fixture → add a `page.route` override in the test).
- [ ] **Step 3:** Commit `R05-T01: phone width checks for the member TradeMind pages`.

### Task 3: Full-size data on member TradeMind pages

**Files:** Create `frontend/e2e/phone-width-full-size.spec.ts`.

**Interfaces:** Consumes Task 1. Local helpers in the spec: `bigName(i: number): string` (alternates `Fictional Company With A Very Long Registered Name ${i} Limited` and `FICTOLONGNAMEWITHNOSPACESFORPHONEWIDTH${pad3(i)}`), `bigSymbol(i)` → `FICTOLONGNAME${pad3(i)}`.

- [ ] **Step 1: Find each page's reads.** Open each page once with `const api = await mockApi(page, { role: 'member' })` and log the requests it makes; build rows by copying the shape of the existing fixture for that endpoint (`e2e/fixtures/*.json` or `mockApi.ts`) so types stay right.
- [ ] **Step 2: Write one test per page**, named `<Page> fits 390 px with full-size data`:

| Page | Path | Override (target sizes) |
|---|---|---|
| Stock page | `/trademind/stock/FICTOLONGNAME001` | stock profile with a 40+ char name, 250 candles, 120-point score trail, every data-check row |
| Stock analysis | `/trademind/stock/FICTOLONGNAME001/analysis` | same overrides |
| Portfolio | `/trademind/portfolio` | summary with crore values; 40 open + 60 closed positions |
| Bot positions | `/trademind/positions` | 40 positions, crore values |
| Records | `/trademind/records` | 150 dated records |

  Each test: URL unchanged, at least one long name visible (`getByText(/FICTOLONGNAME/).first()`), then `expectFits`. For list pages also assert more rows than fit one screen (`document.documentElement.scrollHeight > 844`).
- [ ] **Step 3:** Run `npx playwright test e2e/phone-width-full-size.spec.ts`. Record width failures for Task 5.
- [ ] **Step 4:** Commit `R05-T01: phone width checks with full-size data`.

### Task 4: Classic screens for members without TradeMind

**Files:** Create `frontend/e2e/phone-width-classic-member.spec.ts`.

**Interfaces:** Consumes `PHONE_USE`, `expectFits`, `cutOff` from Task 1 (not `openNewLook`: the classic app shell has no look switch).

- [ ] **Step 1: Account.** `mockApi(page, { role: 'member' })`, then override `/me/plan` with the m4 spec's no-TradeMind plan but `features: ['picks', 'regime', 'bot_portfolio', 'bot_performance', 'track_record', 'model_lab']`, and `/me/capabilities` with `trademind.view: { allowed: false, reason: 'plan' }`. Copy the shapes from `e2e/m4-screen-acceptance.spec.ts:37-45`.
- [ ] **Step 2: Write one test per screen**, named `<path> fits 390 px (member without TradeMind)`: `/home`, `/dashboard`, `/strategies`, `/capital`, `/reports`, `/scans`, `/model-lab`, `/safety`, `/portfolio`. Each: `goto`, `networkidle`, `expect(page).toHaveURL(path)`, then `expectFits`. If the app's own rules send this account elsewhere for a screen (for example `/dashboard` vs `/home`), use the account that does reach it, with a one-line comment naming the rule in `App.tsx`.
- [ ] **Step 3:** Run `npx playwright test e2e/phone-width-classic-member.spec.ts`. Record width failures for Task 5.
- [ ] **Step 4:** Commit `R05-T01: phone width checks for the classic member screens`.

### Task 5: Fix what the checks found

**Files:** each failing page's own CSS/TSX under `frontend/src/` (decided by the failures).

- [ ] **Step 1:** For each failure, read the `cutOff` output (element class + right edge) and fix in that page's styles. Rules from Global Constraints. One commit per page: `R05-T01: <Page> fits a phone screen`.
- [ ] **Step 2:** After each fix, re-run that page's test and the existing sweep for that page.
- [ ] **Step 3:** Changed component with a vitest file → `npx vitest run <file>` passes.

### Task 6: Full check, PR, evidence

- [ ] **Step 1:** `npx playwright test e2e/phone-width-sweep.spec.ts e2e/phone-width-full-size.spec.ts e2e/phone-width-classic-member.spec.ts e2e/m4-screen-acceptance.spec.ts e2e/a11y.spec.ts e2e/visual-regression.spec.ts` → 0 failed (visual skips on Windows). Then the whole e2e suite `npx playwright test` → 0 failed.
- [ ] **Step 2:** `npx tsc --noEmit -p .` clean; `npx vitest run` → 0 failed; `git diff --check` clean.
- [ ] **Step 3:** Push the branch, open the PR `R05-T01: phone width checks for every member screen, with full-size data` (body: what, results, fixes, owner gates; ends with the Claude Code line). Wait for CI `frontend`, `e2e`, `ci-gate` green. If a page passes here and fails on Linux, add room and repeat.
- [ ] **Step 4:** One independent review of the whole PR (no open Critical/Major).
- [ ] **Step 5:** Evidence comment on #227; record the PR and results in the R05-T01 tracker note on PR #963; local DEV-QUEUE and HANDOFF lines. Merge only with the owner's approval. No deploy.
