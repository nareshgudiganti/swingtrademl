# Admin Navigation Simplification (stage A) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Show the owner six Admin entries, each opening existing pages, in both looks.

**Architecture:** `menu.ts` holds six groups; the flat `ADMIN_SECTION.pages` is derived from them, so the highlight, route and account-menu logic keep working. A new `AdminTabs` component draws the page row for the current group. Only front-end files change.

**Tech Stack:** React, react-router, Vite, Vitest, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-05-admin-navigation-design.md`

## Global Constraints

- Work in a new worktree, branch `feature/admin-navigation` from `origin/main`. Copy the spec and this plan into it (both are untracked in the main checkout). Commands below run in its `frontend/`.
- No change under `backend/`. No change to permissions, two-step checks, audit records, confirmations, model logic, risk rules, execution or trial conditions.
- No existing address changes or is removed.
- Do not edit `pages/PaperObservatory.tsx` (Feature 5 owns it) or any other existing page component.
- No Prettier on existing files. Type check: `npx tsc --noEmit -p .`
- Group labels, exact: `Overview`, `Observatory`, `Models & Research`, `Safety & Risk`, `System & Data`, `Settings`; sub-heading `User Management`.
- No push, PR or merge without the owner. Local first.

## Review Focus

- A non-owner typing a new Admin address: sent to Today, no Admin row or tabs flash (Tasks 2, 3).
- Phone width: six groups plus Settings' six tabs scroll, none clipped or unreachable (Task 4).
- Owner opens `/settings` with the Brain on: has a way back; with the Brain off, the classic Settings page is unchanged (Task 3).
- Classic look Overview: readable, not unstyled (Task 3).
- Deep link or refresh on a page deep in a group: right group and tab highlighted (Task 2).

---

### Task 1: Six groups in the menu data

**Files:**
- Modify: `src/trademind/menu.ts`, `src/trademind/newMenu.ts`
- Test: `src/trademind/menu.test.ts`, `newLook.test.tsx`, `newLookW3.test.tsx`

**Interfaces:**
- Produces, in `menu.ts`:
  - `type AdminGroupId = 'overview' | 'observatory' | 'models' | 'safety' | 'system' | 'settings'`
  - `type AdminGroup = { id: AdminGroupId; label: string; pages: Page[]; heading?: { before: string; text: string } }`
  - `const ADMIN_GROUPS: AdminGroup[]`
  - `adminGroupFor(path: string): AdminGroup | undefined` (uses `matches`)
  - `ADMIN_SECTION.pages` equals `ADMIN_GROUPS.flatMap((g) => g.pages)`

Groups, in order (label → address):

| id | pages |
|---|---|
| overview | Status → `/trademind/admin` |
| observatory | Brain decisions → `/trademind/observatory`; Paper observation → `/trademind/paper-observatory` |
| models | Catalogue → `/trademind/model-registry`; Horizon picks → `/trademind/horizon-picks` |
| safety | Control → `/trademind/control`; Risk → `/trademind/risk`; Go-live → `/trademind/golive` |
| system | System → `/trademind/system`; Jobs → `/trademind/jobs` |
| settings | Setup → `/trademind/setup`; Alerts → `/trademind/alerts`; General Setup → `/settings`; People → `/trademind/people`; Invites → `/trademind/invites`; Plans → `/trademind/plans` |

`settings.heading = { before: '/trademind/people', text: 'User Management' }`.

- [ ] **Step 1: Write the failing tests** in `menu.test.ts`

```ts
describe('Admin has six groups', () => {
  it('in this order', () => {
    expect(ADMIN_GROUPS.map((g) => g.label)).toEqual(['Overview', 'Observatory', 'Models & Research', 'Safety & Risk', 'System & Data', 'Settings'])
  })
  it('keeps every page of the old Admin menu in exactly one group', () => {
    const all = ADMIN_GROUPS.flatMap((g) => g.pages.map((p) => p.to))
    expect(new Set(all).size).toBe(all.length)
    for (const p of ['control', 'golive', 'risk', 'system', 'setup', 'alerts', 'observatory', 'paper-observatory', 'jobs', 'invites', 'people', 'plans'])
      expect(all).toContain(`/trademind/${p}`)
    expect(ADMIN_SECTION.pages.map((p) => p.to)).toEqual(all)
  })
  it('finds the group for a path', () => {
    expect(adminGroupFor('/trademind/people')?.id).toBe('settings')
    expect(adminGroupFor('/trademind/golive')?.id).toBe('safety')
    expect(adminGroupFor('/trademind/market')).toBeUndefined()
  })
})
```

Also in `newLook.test.tsx`:

```ts
it.each(['/trademind/observatory', '/trademind/paper-observatory'])('%s highlights Admin, not Evidence', (p) => {
  expect(activeNav(p, true).id).toBe('admin')
})
```

- [ ] **Step 2:** `npx vitest run src/trademind/menu.test.ts src/trademind/newLook.test.tsx`. Expected: FAIL (`ADMIN_GROUPS` not exported).
- [ ] **Step 3: Implement.** Define `ADMIN_GROUPS` above `SECTIONS`; the admin section uses the flattened pages and drops `also: ['/trademind/admin']`. In `newMenu.ts` the admin item becomes `pages: ADMIN_SECTION.pages`, and the two Observatory entries leave `evidence`.
- [ ] **Step 4: Update the tests the new list breaks, without weakening them:**
  - `menu.test.ts` "list no page twice": allow `/settings` as the one address outside `/trademind`.
  - `menu.test.ts` owner-route guard: exclude `/settings` from `ownerPaths` (it is outside this route table).
  - Plans stays the last Admin page and People keeps `{ to, label }`, so those two tests stay as they are.
- [ ] **Step 5:** `npx vitest run src/trademind`. Expected: the only failures are "no `<Route>`" cases for `model-registry` and `horizon-picks` (fixed in Task 3).
- [ ] **Step 6: Commit** `feat(admin): group the Admin menu into six entries`

### Task 2: Draw the six entries and their tabs

**Files:**
- Create: `src/trademind/AdminTabs.tsx`, `src/trademind/adminNav.test.tsx`
- Modify: `src/trademind/TradeMindApp.tsx` (classic shell), `NewLookShell.tsx`, `trademind.css`, `newlook.css`, `topBar.test.tsx`

**Interfaces:**
- Consumes: `ADMIN_GROUPS`, `adminGroupFor`.
- Produces: `default function AdminTabs({ path }: { path: string })`, a `<nav className="tm-subnav" aria-label="<group> pages" data-testid="admintabs">`; returns `null` when there is no group or it has one page. `export const ADMIN_ENTRIES: Page[]` in `menu.ts`: one per group, `{ to: first page, label: group label }`.

Behaviour:
- Classic: when the section is `admin`, the `subnav` row lists the six `ADMIN_ENTRIES`; the active one is `adminGroupFor(pathname)`, not `NavLink`'s own match. `AdminTabs` sits directly below.
- New look: the open Admin item in the sidebar lists the six entries the same way (`data-testid="subnav"`); `AdminTabs` sits above the page, under the header.
- Account menu: `Account and plan`, the six entries, then the existing items.
- The group heading renders as a non-link `<span>` before the page named in `heading.before`.
- Render `AdminTabs` only when `ownerConsole`.

- [ ] **Step 1: Write the failing tests** in `adminNav.test.tsx` (reuse the `render` and `localStorage` stub pattern from `navigation.test.tsx`; run each for both looks)

```ts
it('shows six Admin entries', () => { /* link texts inside data-testid="subnav" equal the six group labels */ })
it('shows the group tabs and heading', () => {
  // render('/trademind/people', true): admintabs links = ['Setup','Alerts','Sign-in','People','Invites','Plans']
  // html contains 'User Management'; the 'Settings' entry and the 'People' tab carry class "active"
})
it('shows no tab row for Overview', () => { /* render('/trademind/admin', true) has no data-testid="admintabs" */ })
it('shows nothing to a non-owner', () => { /* render('/trademind/people', false) has neither admintabs nor 'User Management' */ })
```

In `topBar.test.tsx` pass `ADMIN_ENTRIES` instead of `ADMIN_SECTION.pages` to `AccountMenuList`.

- [ ] **Step 2:** `npx vitest run src/trademind/adminNav.test.tsx`. Expected: FAIL.
- [ ] **Step 3: Implement.** Reuse `.tm-subnav` styles; add only the heading style and, for the new look, what `.tm-new .tm-subnav` does not already cover.
- [ ] **Step 4:** `npx vitest run src/trademind/adminNav.test.tsx src/trademind/topBar.test.tsx` and `npx tsc --noEmit -p .`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(admin): six Admin entries with page tabs in both looks`

### Task 3: Overview in classic, surfaced screens, way back from Sign-in

**Files:**
- Modify: `src/trademind/TradeMindApp.tsx` (routes), `src/App.tsx` (`/settings` branch for an owner with the Brain on), `src/trademind/trademind.css`
- Test: `adminNav.test.tsx`, `newLookW3.test.tsx`, `menu.test.ts`

**Interfaces:**
- Produces: routes `model-registry` and `horizon-picks`, written like `plans`:
  `element={ownerConsole ? <div className="tm-page"><ModelRegistry /></div> : <Navigate to="/trademind" replace />}` (same for `HorizonPicks`). Route `admin`: `ownerConsole ? <AdminHome /> : <Navigate …/>` for both looks.

- [ ] **Step 1: Write the failing tests**
  - `newLookW3.test.tsx`: replace "classic look sends /trademind/admin to Control" with "classic look shows the Admin home": expect `data-page="admin-home"`.
  - `adminNav.test.tsx`: owner at `/trademind/model-registry` and `/trademind/horizon-picks` renders `tm-page` with Admin active; a non-owner gets neither page's content.
  - `menu.test.ts`:

```ts
it('gives /settings a way back to Admin for the owner in TradeMind', () => {
  expect(rootAppSource).toContain('to="/trademind/setup"') // import rootAppSource from '../App.tsx?raw'
})
```

- [ ] **Step 2:** `npx vitest run src/trademind`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.** In `App.tsx`, only inside the `isOwner && status?.brain_enabled` branch, add `<NavLink to="/trademind/setup">← Back to Admin</NavLink>` above `<Settings />`. Leave the `/model-registry` and `/horizon-picks` classic branches as they are. Add classic-look rules (scoped `.tm:not(.tm-new)`) for the classes `AdminHome` uses: `tmn-row-2`, `tmn-card`, `tmn-card-head`, `tmn-card-title`, `tmn-small`, plus any others found in that file.
- [ ] **Step 4:** `npx vitest run` and `npx tsc --noEmit -p .`. Expected: all PASS.
- [ ] **Step 5: Commit** `feat(admin): Overview in both looks, registry and horizon picks inside Admin`

### Task 4: Browser tests and the localhost check

**Files:**
- Modify: `e2e/journeys.spec.ts` (section 5), `e2e/deletion.spec.ts` ("Admin menu" block), `e2e/a11y.spec.ts` only if it fails

- [ ] **Step 1: Update `journeys.spec.ts`:** clicking `nav-admin` lands on `/trademind/admin`; for each group click it in `subnav`, then each tab in `admintabs` (skip Sign-in, which leaves the shell), asserting the URL and that `.tm-page` is visible; account menu has menu items `Overview` and `Settings`.
- [ ] **Step 2: Update `deletion.spec.ts`:** click `Settings` in `subnav`, then `People` in `admintabs`.
- [ ] **Step 3: Add to `journeys.spec.ts`:** at a 390px-wide viewport on `/trademind/setup`, clicking the `Plans` tab reaches `/trademind/plans`.
- [ ] **Step 4:** `npm run e2e:typecheck` then `npx playwright test`. Expected: all PASS. A failure on a page this change did not touch is reported, not fixed here.
- [ ] **Step 5: Commit** `test(admin): browser journeys for the six Admin entries`
- [ ] **Step 6: Localhost.** Merge the branch into `dev-integration`, run `refresh-local.ps1`, then use the `browser-automation` skill at `localhost:5173`: every Admin tab in both looks, desktop and 390px, no console errors. Give the owner the screenshots and stop. Ask before any push or PR.
