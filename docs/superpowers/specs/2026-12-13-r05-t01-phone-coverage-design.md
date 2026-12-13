# R05-T01: phone coverage for member screens (design)

13 Dec 2026, IST. Tracker task **R05-T01** (Required application screen acceptance). Owner decisions of 13 Dec 2026:
hold lifted, approach A, member screens only.

## Why

R05 (Application experience) has one open task. Its last gap, found on 13 Dec
([#227 comment](https://github.com/nareshgudiganti/swingtrademl/issues/227#issuecomment-7667005533)), is phone layout:
only Today and Discover are tested on a phone with full-size data, and several screens members use have no phone check.
The owner wants R05 finished in one session: the gap closed, merged after one independent review and the owner's
approval, then owner acceptance. Deployment stays a separate owner decision.

## Goals

1. Every member screen is opened at phone width (390 x 844, touch) and passes the existing "fits" rule:
   no page-level sideways scroll, and nothing cut off at the screen edge unless it sits inside its own scroller.
2. The member TradeMind pages that show lists or tables are also checked with **full-size fictional data**: long lists,
   long company names, wide tables.
3. Any layout these checks break is fixed in that page's own styles or markup, in the same PR.

## Which screens count as member screens (my call)

A member screen is one the member menu shows (`frontend/src/trademind/menu.ts` pages without `ownerOnly`, and the
classic `App.tsx` screens a plan account can open), plus the pages those link to: the stock page, its analysis page,
Picks (`/trademind/dashboard`) and Account. Two pages a member can reach only by typing the address are **out**:
My Watchlist (owner-only in the menu) and the Groww tracker (in no menu; Groww work is parked by the owner).

## Non-goals

- Owner and admin pages (Paper journal, Watchlist, Groww tracker, alerts, compare, control, jobs, people, plans, system,
  risk, observatory, golive, setup, invites, holdings, shadow-test, admin). Their existing phone checks stay as they are.
- The tester-only manual test page.
- Screenshot (visual-regression) tests: rejected (approach C).
- Changing the shared fake backend `frontend/e2e/support/mockApi.ts`: rejected (approach B). Only additive route
  overrides inside the new tests.
- Any backend, API, data, trading, sizing or risk change. Any change to what a page shows or says.

## Anti-goals (a failure even if the tests pass)

- A fix that hides content to make a page "fit" (cutting off numbers, dropping columns, `overflow: hidden` on the page).
  Wide tables go inside their own horizontal scroller; long names wrap or are shortened with the full name still
  readable (title or wrap).
- A check that passes because the page redirected or showed an error instead of the real screen.
- Real stock names, real prices or anything copied from production. Fictional data only (`FICTO…` style symbols).
- Flaky tests: fixed waits as the only sync, or randomness.

## Constraints

- One task, one branch, one PR: `test/r05-t01-phone-coverage`, PR title starts `R05-T01:`. No stacked PRs.
- No Prettier on existing frontend files. `npx tsc --noEmit -p .` must stay clean. Run the frontend unit tests (`vitest`) for
  any page whose code changes.
- Playwright runs here on Windows; the CI runner is Linux. Text renders wider on the runner, so fixes need real room to
  spare, not a pixel.
- Risk rules, paper-only trading and the secrets rules are untouched (no app logic is in scope).

## Approaches

- **A. Extend the existing phone sweep (chosen by the owner).** Reuse `phone-width-sweep.spec.ts`'s fit rule. Add the
  missing member screens and full-size data layers that live in the tests only. Fix whatever breaks.
- B. A full-size switch in the shared fake backend. Reusable, but touches the file about 30 specs depend on. Rejected.
- C. Phone screenshots for every screen. They show change, not overflow, and the images can only be made in CI.
  Rejected.

## Design

### Shared helper (my call)

Move the fit rule (`cutOff()` and the 390 px constants) from `phone-width-sweep.spec.ts` into
`frontend/e2e/support/phoneFit.ts`, unchanged in behaviour, and import it back. That lets the three parts below sit in
separate files, so they can be written side by side without editing the same file. The 12 Dec green result of the
existing sweep must not change.

### Part 1: full-size data on the member TradeMind pages

New file `frontend/e2e/phone-width-full-size.spec.ts`. New look only (my call: the classic look is hidden in the live
app). For each page, layer `page.route` overrides on top of `mockApi(page, { role: 'member' })`, with the same plan setup
as the m4 spec's "member+trademind" mode:

| Page | Route | Full-size data |
|---|---|---|
| Stock page | `/trademind/stock/FICTOLONGNAME001` | long name; long score trail and history; all data-check rows |
| Stock analysis | `/trademind/stock/FICTOLONGNAME001/analysis` | same stock |
| Portfolio | `/trademind/portfolio` | ~40 open and ~60 closed paper positions, long names, large rupee values (crores) |
| Bot positions | `/trademind/positions` | ~40 positions, long names |
| Records | `/trademind/records` | ~150 dated records, long names |

Today and Discover are already covered by the m4 120-idea test, so they are not repeated. The builder reads each page's
API calls to find which endpoints to override, and builds rows from the existing fixture shapes so the types stay right.
Each test first asserts that the page's real content rendered (a heading or row that exists only on that page), then
applies the fit rule.

### Part 2: member TradeMind pages missing from the sweep

Add to the sweep, new look, member account: Market (`/trademind/market`), Picks (`/trademind/dashboard`), Learn
(`/trademind/learn`), Account (`/trademind/account`), AI decision (`/trademind/ai` and
`/trademind/ai/FICTO…`). These go in a new `describe` block in `phone-width-sweep.spec.ts`, so the existing 8-page x
2-look loop is left exactly as it is. Each asserts that the page rendered, not a redirect.

### Part 3: classic screens for members without TradeMind

New file `frontend/e2e/phone-width-classic-member.spec.ts`. A member whose plan has no TradeMind lives in the classic
app shell (`App.tsx` screens). Account: `role: 'member'` with a plan override that has no `trademind` feature but has
`bot_portfolio`, `bot_performance`, `track_record` and `model_lab`, so every classic member screen can open. Screens:
`/home`, `/dashboard`, `/strategies`, `/capital`, `/reports`, `/scans`, `/model-lab`, `/safety`, `/portfolio`. Where a screen is
not open to such an account by the app's own rules (for example `/home` vs `/dashboard` depends on the plan), the test
uses the account that does reach it, and says so in a comment. Sparse fake data is enough here. Full-size data for these
screens is not in scope.

### Part 4: fixes

Run parts 1 to 3. For each failure, fix the page's own CSS or markup. Rule: wide tables get their own horizontal
scroller; long names wrap or are truncated with the full name kept readable; nothing is hidden. Re-run the whole phone
set (old sweep + new files + m4 phone + a11y phone blocks) after the fixes.

## How the work splits

Parts 1, 2 and 3 are independent once the shared helper exists. Order:
1. Shared helper (small, first).
2. Parts 1, 2 and 3 in parallel (separate files).
3. Part 4 page by page, after the failures are known. Two fixes on the same page are done by one person.
4. One full phone run, `tsc`, vitest for changed pages, then one independent review of the whole PR.

## Done means

- All new and existing phone checks pass locally, and CI (`frontend`, `e2e`, `ci-gate`) is green on the PR.
- Evidence comment on #227; tracker R05-T01 test evidence updated in its own small docs step.
- One independent review with no open Critical or Major, then the owner's approval to merge. Owner acceptance of R05-T01
  after that. No deploy.

## Left to the builder

- Exact endpoints and row shapes per page, from the page code and `mockApi.ts`.
- Exact row counts (the numbers above are targets, not rules), as long as each page shows more rows than fit on one
  phone screen and at least one name of 40+ characters.
- How each test proves the real page rendered.
