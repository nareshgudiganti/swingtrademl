# Admin navigation simplification (stage A)

**Status:** Approved and built (5 Dec 2026, IST). After review the owner renamed "Sign-in" to "General Setup".
**Code read:** `origin/dev-integration` `ee790514`.

## Intent

Admin has 12 menu entries (13 in the new look) with overlapping jobs. Reduce them to six, reusing the
existing pages.

- **Goals:** six entries; every existing page still reachable; hidden owner screens listed.
- **Not goals:** merging or rewriting pages, new features, new APIs, migrations, CI work.
- **Failure even if it "works":** a page becomes unreachable, a permission or two-step check weakens, or a
  safety action loses its confirmation.

## Approaches

| Approach | Trade-off |
|---|---|
| **A. Regroup the menu only** (chosen) | Small and reversible; overlapping content inside pages remains |
| B. A, then move cards and tabs between pages | Removes overlap; touches page code and the two-step prompt. Later, separately approved |
| C. Six new combined pages | Large refactor the owner ruled out |

## Layout

| Admin entry | Tabs (existing page, address) |
|---|---|
| Overview | Status (`/trademind/admin`) |
| Observatory | Brain decisions (`/trademind/observatory`), Paper observation (`/trademind/paper-observatory`) |
| Models & Research | Catalogue (Model registry), Horizon picks |
| Safety & Risk | Control, Risk, Go-live |
| System & Data | System, Jobs |
| Settings | Setup, Alerts, General Setup; **User Management:** People, Invites, Plans |

- Selecting an entry opens its first tab. An entry with one tab shows no tab row.
- Until stage B, whole pages stay together: Control keeps its Zerodha and price cards; Setup keeps stocks,
  price history, strategies and model checks; People keeps its inner tabs, including Change log, Models,
  Late prices, Split prices, Release switches and Parts of the app.

## What changes

1. **Menu data** (`trademind/menu.ts`, `newMenu.ts`): the flat Admin list becomes six groups. Both looks and
   the account menu use the same groups. The new look's sidebar lists the six; tabs appear above the page.
2. **Evidence** (new look): Observatory and Paper Observatory are removed from its menu, leaving Learning &
   trial. The existing link from the Evidence page to the Observatory stays.
3. **Overview in the classic look:** shows the existing status page instead of redirecting to Control.
4. **Surfaced screens:** Model registry and Horizon picks get owner-only addresses inside TradeMind, framed
   the same way Plans is today. Their old addresses keep working.
5. **General Setup:** opens the existing `/settings` page, with a way back to Admin added.

## Constraints

- No existing address changes or is removed.
- No change to server code, permissions, two-step checks, audit records, confirmations, model logic, risk
  rules, execution or trial conditions.
- Non-owners see no Admin entry and are redirected from every Admin address, including the new ones.
- Paper Observatory's page is not edited (Feature 5 owns it).
- No Prettier on existing frontend files.

## Left for later (not in A)

- Retiring the duplicate per-person plan control on Plans (People has the same control).
- Moving Broker connection, refresh prices, stock and price-history setup, model checks and People's data tabs.
- A historical replay tab, once a replay screen exists.
- Server health, Telegram send history (#517) and service-key screens.

## Notes for other work

- **Feature 5:** its draft redesign puts daily observation at `/trademind/paper-observatory`, which shows
  replay results today. Feature 5 decides where replay goes. Its planned "Settings" tab should be named
  "Observation settings".
- **Feature 11 (#236, #290):** use this layout as input to the Admin requirements.

## Acceptance

- Six Admin entries in both looks and in the account menu.
- Every page in the old Admin menu is reachable from exactly one entry, which is the one highlighted.
- The two Observatory pages highlight Admin, and Evidence no longer lists them.
- A non-owner opening any Admin address is redirected.
- Menu and navigation tests updated; `npx tsc --noEmit -p .` passes; affected browser tests pass.
- Checked on localhost at desktop and phone width before anything goes towards `main`.

## Left to the builder

Group data shape, tab-row styling, and how the User Management label sits in the Settings tab row.
