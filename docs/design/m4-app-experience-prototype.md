# M4 prep: TradeMind app experience prototype (#320)

DEV-04, 8 Dec 2026 (IST). Branch `proto/dev04-app-experience`. Confirmed by DEV-01 as M4 prep only. Nothing here is
merged to main or wired into the app until the owner reviews it and M4 is approved.

## What it is

An interactive prototype of the whole TradeMind app. It runs on its own, with invented data, in
`prototypes/app-experience/`.

- **One dataset.** All 12 screens read one fictional "Central Intelligence" dataset (`src/intel/central.ts`):
  10 invented companies, 10 trading sessions (23 Nov to 7 Dec 2026, with 24 Nov a holiday), 4 models, a practice book
  per role, a mock Groww file and Admin status.
- **No one-off numbers.** The same pure reads (`src/intel/select.ts`) feed every screen. Two screens cannot disagree
  about a price, a score or a profit.
- **Isolated:**
  - It has its own `package.json` and Vite app on port 5199. The app's build, type check and tests never see it.
  - A build guard (`vite.config.ts`, `REUSE`) refuses any app file except 5 allow-listed ones. The API client and the
    live hooks are refused.
  - There is no `fetch`, storage or broker code. `src/isolation.test.ts` checks all of this.
- **Reused from the real app, unchanged:**
  - the design system: `trademind.css`, `newlook.css`, `newlook-w2.css`;
  - the score wording: `scoreText.ts`;
  - the shipped #390 read contract `api/stockIntelligence.ts`, as types only. Each stock page can show its payload.
- **Invented on purpose:** symbols end in a digit (`ORBIT1`) and ISINs start `INZZ`. A ribbon on every screen says
  "fictional, practice only, not investment advice". No screen can buy, sell, approve, send or connect anything.

### Run it

```bash
cd prototypes/app-experience
npm install
npm run dev        # http://localhost:5199
npm test           # 35 tests: data integrity, selectors, isolation
npm run build      # type check + production build of the prototype only
```

At the top of every screen, three controls demonstrate the behaviour:

- **As of:** every screen moves to that evening and shows nothing after it.
- **Role:** owner, tester, member (Pro) or free.
- **Desktop / Phone.**

## Screen inventory

| # | Screen | Route | Owner | Tester | Member | Free | What it demonstrates |
|---|---|---|---|---|---|---|---|
| 1 | Dashboard | `#/dashboard` | ✓ | ✓ | ✓ | ✓ | Headline, 4 tiles, book-value chart, watchlist today, data-freshness list |
| 2 | Today Actions | `#/today` | ✓ | ✓ | ✓ | ✓ | Answer first; market mode with reason; ideas with plan; "close to an idea"; holdings that need a look. Empty states for no ideas or a cautious market |
| 3 | Discover | `#/discover` | ✓ | ✓ | ✓ | top 3 | Filters (decision, sector, look-ahead), score as rank, data chips, watch toggle; 15-session research for owner and tester only |
| 4 | Stock details | `#/stock/:security_id` | ✓ | ✓ | ✓ | 3 sessions | One company, one id (ISIN, old symbol, broker name, "appears in"); price and score charts; daily history table with market, decision, score, model and data per session; freshness per input; model trust; research chart; #390 payload |
| 5 | Watchlist | `#/watchlist` | ✓ | ✓ | ✓ | ✓ | Decision then → now, score and price change since added, data chips; per role |
| 6 | Portfolio | `#/portfolio` | ✓ | ✓ | ✓ | empty | Practice book; one profit definition; plan-progress bar (stop, half-out, target); closed trades with reason; value over time |
| 7 | Groww Tracker (mock) | `#/groww` | ✓ | ✓ | ✓ | locked | Import matching by ISIN, by old symbol, by name with confirmation, and unmatched; hold/monitor/reduce/exit read per matched row |
| 8 | Market | `#/market` | ✓ | ✓ | ✓ | ✓ | Mode per session with reason, up/down counts, "index data late" day, index move, sector strength |
| 9 | Reports | `#/reports` | ✓ | ✓ | ✓ | locked | Every idea and its 5-session result vs every-stock baseline; "still running"; definitions |
| 10 | Research observatory | `#/observatory` | ✓ | ✓ | locked | locked | Score provenance chain, model registry (status, training window, recipe, approval), evidence progress to 100 picks, model per session |
| 11 | Admin | `#/admin` | ✓ | locked | locked | locked | Data sources (fresh/late/failed), jobs, switches with who can change them (read only), people and plans, audit |
| 12 | Settings and account | `#/settings` | ✓ | ✓ | ✓ | ✓ | Profile, plan, practice-only mode, quiet hours, trading plan, mock delete flow |
| — | About this prototype | `#/inventory` | ✓ | ✓ | ✓ | ✓ | This matrix in the app, plus "things to try" |

A locked screen says why ("part of the Pro plan", "owner only") instead of disappearing silently when opened by link.

**Desktop:** the new-look sidebar.

**Phone** (the Phone toggle, or any window under 760 px):
- bottom tabs (Today, Discover, Portfolio, Watchlist) plus a More sheet;
- one column;
- no sideways scrolling, checked at 390 px.

### Built-in demonstrations

| Topic | Where to see it |
|---|---|
| Unified identity | Tidal Ports (`1005`) is `TIDAL3`, but the Groww file still says `TIDALP1` and has no ISIN. It matches by old symbol and shows as one company on every screen |
| Daily history | As-of picker + stock history table. On 26 Nov the index data was late, so the day is No new trades and Today has no ideas |
| Provenance | The 5-session model switches from `5d-v2` to `5d-v3` on 27 Nov. It shows in the history table, the score chart note and the observatory timeline. Each row carries its snapshot id |
| Missing data | Quill (`1007`) has no new price from 4 Dec, so it is capped at Watch. Marigold (`1006`) has no company results. Cedar (`1010`) has no news from 3 Dec. Nimbus (`1008`) is too new to score, so the screen says why instead of showing a number |
| Caution only | No Trade on a Careful or No-new-trades day, from a research model, or with an old price. A dataset test enforces this |
| Research evidence | Observatory evidence cards (picks vs 100 needed, vs baseline), Reports idea results |
| Role visibility | Role switch; free-plan limits (3 Discover rows, 3 history sessions); locked screens explain themselves |

## UX gaps found (for #320 / M4)

"Verified" means checked in the code on main `1361961e`. The others are prototype findings to decide.

1. **Testers and research (verified).** `GET /ml/stock-intelligence` includes research horizons only for the owner
   (`ml.py`, `include_research=principal.is_owner`). The prototype shows research to testers, behind a switch.
   **Owner decision:** should testers see 10/15-day research?
2. **Members and stock intelligence (verified).** `api/stockIntelligence.ts` says members get 403 today, so their
   Discover, Watchlist and Groww screens cannot use the shared stock record yet. M2 exit criterion: one `security_id`
   across those screens for members too.
3. **Freshness per input is not in the contract (verified).** `IntelContext` carries one price `state` and
   `latest_bar_date`. There is no company-results or news freshness, and no list of missing inputs. The prototype needs
   them for its data chips (contract C-1).
4. **Provenance stops at the model (verified).** `IntelRecord.model.id` is a number and `input_cutoff` is a date. There
   is no data-snapshot id and no recipe hash on the record, so "trace this score" cannot reach the snapshot from the
   stock page. The prototype puts `snapshot_id` in `provenance` (the type allows extra keys) as a proposal.
5. **Before vs after costs.** In the prototype, Reports computes idea results before costs, while the evidence cards
   quote results after costs. The real app has the same split across Records, Shadow Test and the observatory
   (TARGET-ARCH G12: profit defined four ways). One costs rule and one label are needed on every screen that shows a
   result.
6. **"Why can't I see this".** The real app hides menu items by role and plan, but a direct link to a hidden page does
   not consistently explain why. The prototype shows one locked card with the reason. It needs the M3/M7 capability
   map (`/me/capabilities`, not built: TARGET-ARCH §0 note) to drive it from one place.
7. **The free plan on history and Discover.** The limits are prototype guesses (3 rows, 3 sessions). The owner sets the
   real ones in the plan map.
8. **Groww name matches need a confirmation step.** The prototype keeps a per-browser "Yes, this is …". The real flow
   needs a stored confirmation (#388 is parked, so this is design only).
9. **Market history.** No endpoint returns the market mode per past session with its reason. Today shows only the
   latest run (contract C-2).
10. **Phone navigation.** The real new look turns the sidebar into a scrolling top row on phones. The prototype tests
    bottom tabs plus More, which keeps Today, Discover, Portfolio and Watchlist one tap away. To decide with the owner.
11. **Plan progress.** The prototype draws the return between the stop, half-out and target. Today the real
    position screens compute plan states in the browser (TARGET-ARCH G9). The server should send the plan state.

## Integration contracts needed

Per-stock intelligence uses the **existing** #390 contract (`StockIntelligenceDetail`). `select.ts → intelDetail()`
shows the exact mapping, trimmed by role the way the real endpoint trims it. The shapes below are **proposals**,
typed in `src/intel/types.ts`. Each new endpoint needs the owner's approval, and any table needs a migration review.

| Id | Contract | Proposed read | Closest today | Screens |
|---|---|---|---|---|
| C-1 | Freshness per stock per session: prices, results, news dates and the missing list | add `freshness` and `missing` to `IntelRecord` (or `IntelContext`) | `IntelContext.state`, `latest_bar_date` | Dashboard, Today, Discover, Stock, Watchlist |
| C-2 | Market day: mode, plain reason, index move, index-late flag, per session | `GET /market/days?until=` | brain latest run (market mode today only) | Today, Market, Stock history |
| C-3 | Practice positions with **server-computed** half-out, exit, reason, sessions held, realised and unrealised | `GET /me/paper/positions?as_of=` | paper portfolio endpoints (P&L defined several ways) | Portfolio, Today, Dashboard |
| C-4 | Broker holding row → `security_id` with match method (`isin`, `former_symbol`, `name_needs_confirm`, `unmatched`) | `GET /me/broker/holdings` | Groww tracker (parked, #388) | Groww Tracker, Stock "appears in" |
| C-5 | Model card and evidence: status, training window, recipe hash, approval, used-from/until, picks vs needed, verdict vs baseline after costs | `GET /research/models`, `GET /research/evidence` | model registry, observatory endpoints | Research, Stock "trust" card, Reports |
| C-6 | Feeds and jobs status in plain words, switches with who may change them | `GET /admin/status` | `/admin/jobs`, ingest status, module switches | Admin |
| C-7 | One visibility map per role and plan, with the reason for each hidden screen | `GET /me/capabilities` | `core/plans.py` FEATURES + `ROUTE_RULES` (G2) | Every screen (menu + locked card) |

## Next steps

These are for the owner to approve. None has started.

1. The owner reviews the prototype (run locally, or screenshots on request) and decides the gaps above (1, 7, 10
   first).
2. The agreed contracts get matched to existing M2/M3/M4 issues. New issues only where none fits (DEV-01 decides).
3. One screen at a time moves into the real app under M4, reusing the prototype's selectors as the
   "server-computed" target shapes. The classic look keeps its retirement rule (2 weeks, parity check, owner OK).
