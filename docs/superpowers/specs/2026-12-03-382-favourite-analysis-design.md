# #382 Analyze favourite stocks added outside Discover: design

Status: DESIGN ONLY, 2026-12-03 (IST). No application code. Based on `origin/main` e42c3faf.
Nothing here was checked on production. Parent #232. Builds on #389 (identity), coordinates with #388 (Groww Tracker),
#335 (plans), #330 (snapshots), #377 (model evidence), #381 (holding guidance).

## 1. Plain-English summary

A customer adds Kalyan Jewellers. Kalyan is not in Discover, so nobody has been collecting its prices or scoring it.
Today the app lets them add it and then shows nothing useful: no price history is fetched, so there is no score.

What the person should see, one line at a time, never a made-up number and never "BUY":

| What is true | What the card says |
|---|---|
| Just added, prices not fetched yet | "Added. We are collecting its price history. Usually ready after tonight's update." |
| Prices fetched, tonight's scan not run | "History ready. Its first score comes with tonight's scan (after 16:30)." |
| Scored | "Score 62 from the 3 Dec close. Model: <name> <version>, 5-day view. A score is not a buy signal." |
| Company too new / too little history | "Too new to score: it needs about a year of trading history and has 140 days." |
| No model fits this kind of stock | "We do not have a model that covers this kind of stock yet, so we show no score." |
| Newest price is old | "Last price is from 27 Nov. We will not score on old prices." |
| Our data source failed | "We could not fetch its prices today. We will try again tomorrow." |
| Not a normal NSE share (index, ETF) | "This is not a company share, so it cannot be scored." |

Adding a favourite never changes what the bot trades, never changes Discover's ideas, never touches the blind trial's
fixed stock lists, and never places an order. Another customer adding the same stock shares one price download, but
neither sees the other's list.

## 2. As-built inventory (verified in code)

All paths under `backend/src/swing_trade_ml/` unless noted.

**Adding and listing (works today)**
- `api/v1/endpoints/my_watchlist.py:170-192` search by symbol or name, NSE and active only, 8 hits.
  **Defect:** no `instrument_type` filter, so index rows (created with type INDEX, `services/ingestion.py:238-298`:
  benchmark, sector indices, INDIA VIX) are searchable and addable. Scan code excludes them
  (`services/scan_readiness.py:100`, `services/horizon_nightly.py:208`).
- `:195-224` `add_stock`: needs an active NSE `Instrument` row (`_instrument` `:117-124`, the full NSE EQ dump,
  `services/ingestion.py:175-205`), 50-stock cap as a constant (`MAX_ITEMS`, `:38`), re-add clears `removed_at` and **resets
  `added_at`** (`:219-221`). It schedules no data collection and no scoring.
- Idempotent on a repeat add (`:203-204`) and account-isolated (`_me` `:45-49`, unique key
  `db/models/user_watchlist.py:47`). **Gap:** two simultaneous first-time adds are check-then-insert (`:202-217`) with no
  IntegrityError handling, so the loser would get a 500, not the existing row.
- `db/models/user_watchlist.py:41-44` has a nullable `security_id` (migration `secid01`,
  `backend/alembic/versions/20261126_1300_security_id_columns.py`). Nothing reads or writes it; `add_stock` does not set it.
- Header docstrings say nothing in trading or the brain reads the list (`my_watchlist.py:9-12`, `user_watchlist.py:1-7`).

**Data collection (the missing piece)**
- Daily candles are fetched for: watchlisted instruments, every strategy's own symbols, and Groww-held symbols only
  (`workers/jobs.py:437-460`; `_ingest_groww_held` `:469-484`, which uses `groww_held_symbols`,
  `services/groww/apply.py:484-495`, filtered to `held_state == HELD`). A manual favourite has `held_state` unknown, so
  **its prices are never collected** unless it already sits in another universe. Precedent to copy: `_ingest_groww_held`
  keeps `is_watchlisted` untouched and has its own try/except.
- Fetch mechanics: `services/ingestion.py:438-499` `backfill_instrument` (default 1825 days, `core/config.py:213`;
  Kite's daily span limit is 2000 days, `:34-43`, so a first backfill is about one provider call). `RATE_LIMIT_SLEEP = 0.35`
  after each call (`:45-46`, `:491`). A failed window is logged and swallowed (`:479-487`), and `_backfill_many`
  records 0 bars (`:546-550`): **provider failure and "no data" look identical afterwards.**

**Scoring**
- `services/held_read.py:220-284` `score_tracked_stocks` already scores every active favourite of any person
  (`:236-245` selects by `UserWatchlistItem.symbol`, not by Groww link), once per nightly scan
  (`workers/jobs.py:926-936`), writes ledger rows with `source="tracker"` (`:275-277`) and writes explicit `missing` rows
  for stocks it could not read (`:273-274`). Display only.
- Limits: it uses one reference model, the large-cap one (`:257`). The strategy returns nothing under 260 daily bars
  (`strategies/ml_swing.py:87-94`), indistinguishable from other misses (a `missing` row with no reason). Unmapped
  sector falls back to the benchmark (`ml/sector_map.py:258-272`), so a stock outside the mapped set is scored with a
  neutral sector input. I found no per-stock size group; size is only a property of a model name (`strategies/tier.py:9-19`).
- Ledger contract: `docs/architecture/IDENTITY-READ-API.md:55-93`. `tracker` rows are "never part of a scan's universe"
  (`:66-68`), statuses `scored|missing|stale|late|no_score` (`:69`), per-horizon read via `ledger.session_state` (`:73-83`).

**Universes kept separate today**
- Bot and brain: `services/engine.py:39-52`, `brain/universe.py:30-59`, `services/scan_readiness.py:84-100`: all key off
  `is_watchlisted` plus active strategies' lists. h05 and the brain's research jobs do the same
  (`brain/lanes/h05_service.py:241`, `ml/predict.py:141`, `brain/walk_forward.py:276`).
- Frozen for the trial (`backend/tests/trial_freeze.json`): `services/engine.py`, `brain/universe.py`, `ml/predict.py`,
  `strategies/ml_swing.py`, `strategies/tier.py`, `ml/sector_map.py`, `ml/features.py`, `services/risk.py`,
  `services/limits.py` and the brain modules. **Not frozen:** `workers/jobs.py`, `services/held_read.py`,
  `services/ingestion.py`, `my_watchlist.py`. This design touches none of the frozen files.

**Screens**
- `frontend/src/trademind/pages/WatchlistNew.tsx` ("+ Add a stock", `:81`; hint `:242`) and
  `frontend/src/trademind/watchlistRules.ts:26,45-61`: the word, rank and "waiting for" come **only** from the Brain's
  last run, else "The brain did not check this stock on its last run". A favourite scored by the tracker is not shown here;
  `my_tracker` (`my_watchlist.py:311-386`) shows tracker prices and the stock's score trail, with no state explanation.

**Plans**
- Free/Pro data in `core/plans.py:87-131`; LIMITS has no favourites entry, so the 50 is the same for everyone.
  `core/capabilities.py` exists (#335 registry). Self-service routes need no plan check (`my_watchlist.py:3-8`).

**Identity (#389, on main)**
- `services/identity/__init__.py:166-216` `resolve`/`get_ref` (read only, `None` on doubt), `identity/consumers.py:20-34`
  adapters, `identity/writer.py:133-176` `ensure_for_instrument`/`backfill_instruments` (writers; #389 keeps their callers
  admin-only), ISIN source = Groww holdings only, `isin` nullable (#389 decision 3).

## 3. Proposed design

### 3.1 Principle: derive the truth, store only what cannot be derived

A favourite's state is a pure function of facts the app already stores, plus one small shared record of data-preparation
attempts. No new service, no new queue product.

### 3.2 Identity resolution (build on #389, do not duplicate)

1. At add time: keep `_instrument` (active NSE row) and add a kind check: `instrument_type == "EQ"` only. An index is
   refused with "That is an index, not a company share." SME and ETF rows are typed EQ in the dump (`ingestion.py:175-179`)
   and cannot be told apart from the data we hold: they follow the normal path and end in "insufficient history" or
   "no model" if so (decision D3).
2. Resolve with the read contract only: `consumers.security_for_symbol(db, symbol)` (returns `None` on doubt). If it
   resolves, fill the already-existing `user_watchlist_items.security_id` (an UPDATE of an existing nullable column, no
   migration). If it returns `None`, the favourite is added anyway and shows "Identity check pending" until the owner-approved
   backfill (`identity/writer.py:176`) links it. The customer request path never calls writers.
3. Do not put `security_id` in any API response yet (#389 decision 8: #414 tenant-isolation tests first). The key is
   internal, used to read the ledger (`ledger.history`, `ledger.session_state`) and to deduplicate preparation.
4. Dedup key for preparation = `instruments.id` (one price series per instrument) with `security_id` carried when known,
   so a future rename does not fork the series.

### 3.3 The truthful state machine

One function `favourite_state(item) -> {state, reason_text, as_of, model, horizon_days, score|None}` computed on read
(for a whole list in three queries: items+instruments, last candle date + bar count per instrument, newest `tracker`
ledger row per instrument). Order of checks, first match wins:

| # | state | Test (real source) | Shows a score? |
|---|---|---|---|
| 1 | `not_a_share` | `instrument_type != "EQ"` or `is_active` false | no |
| 2 | `identity_pending` | `security_id` null (informational, does not block 3-9) | no effect |
| 3 | `waiting_for_data` | 0 daily candles and no failed attempt on record | no |
| 4 | `provider_failure` | latest prep attempt failed and still fewer candles than the minimum | no |
| 5 | `insufficient_history` | candles exist, bars < model's minimum (260 today, `ml_swing.py:87-94`) | no |
| 6 | `stale_data` | newest candle older than the last finished session by more than 1 trading day (`core/market_session`) | no (last score kept, labelled by its date) |
| 7 | `unsupported_model` | no active model covers it (see 3.6) | no |
| 8 | `waiting_for_scan` | enough bars, fresh candle, no ledger row for that session | no |
| 9 | `analyzed` | ledger row `status = scored` for the newest session | yes |

Ledger gaps are never read as zero (`IDENTITY-READ-API.md:62`). A `missing` row with a recorded note maps to 5 or 7;
a `missing` row with no note shows "Could not be scored; reason not recorded" (honest, never guessed).

Slice 1 improves the one writer that exists: `score_tracked_stocks` puts the reason in the ledger `note` (too few bars,
no model output, stale candle) instead of a bare miss.

### 3.4 Deduplicated data preparation and scoring, on existing infrastructure

No new infrastructure: APScheduler job, Postgres, the existing Kite ingest code.

- **The queue is a query.** "Favourites needing preparation" = distinct instruments on any active favourite with fewer than
  the minimum bars, or whose newest candle is older than the last session, and not already covered by the normal daily
  ingest set. Two users on one stock produce one row. No user id enters the shared record.
- **Nightly top-up** (inside `daily_ingest`, `jobs.py:442-460`): add the distinct active favourite symbols to the set
  already built there, same as `_ingest_groww_held`: own try/except, `is_watchlisted` never touched, NSE only
  (`backfill_symbols(..., exchange="NSE")`, `ingestion.py:518-537`). Incremental, so about one small call per stock.
- **First-time preparation** (so the person need not wait until tomorrow): a job every 10 minutes during the day
  (`workers/scheduler.py`, same style as `scan_retry`) that takes unprepared favourites, oldest first, at most N per run
  (proposed N = 5, about 7 calls with the 0.35 s sleep, `ingestion.py:46`), under a Postgres advisory lock like
  `brain/queue.py:67`/`services/entry_lock.py:69` so two workers never double-fetch. Paused while the nightly ingest or scan runs.
- **Quotas on the shared data source** (to be confirmed as numbers by the owner, D4): per run N=5, per day M=100 stocks
  newly prepared in total; one failure does not stop the rest. A stock past the day's cap shows `waiting_for_data`
  with "In line for tonight", never a false error.
- **Failure memory** (needed so provider failure is truthful): one small shared table
  `favourite_prep_attempts(instrument_id PK, last_attempt_at, last_ok_at, outcome, bars_after, attempts, reason)`.
  `backfill_instrument` swallows window errors today (`ingestion.py:479-487`), so the preparation job wraps it, compares bars
  before/after, and records `ok | no_data | provider_error | kite_not_logged_in`. Backoff: retry after 1 h, 6 h, then
  daily; stop after 7 days and show `provider_failure` with "We could not get data for this stock". **This table is a
  migration: owner decision D1.** Without it, state 4 cannot be shown truthfully (the failure is only in logs).
- **Scoring** stays in the nightly scan hook (`jobs.py:936`), so a score is always the finalized session close and the
  "waiting for next scan" state is real. Optional later (slice 4): score one stock right after its first preparation,
  only if the newest candle is a finished session, writing the same `tracker` ledger row; a re-run is a no-op by the
  ledger rule (same value, `IDENTITY-READ-API.md:61`).
- Reads are point-in-time: the scorer uses candles up to the stock's newest finished session, as `score_tracked_stocks`
  does now; no look-ahead is introduced.

### 3.5 Keeping favourites apart from Discover and sealed universes (provenance)

- Provenance = ledger `source = "tracker"` (already defined, `IDENTITY-READ-API.md:66-68`), plus the favourite item itself.
  Nothing else gets a new origin value; no ledger migration. The label shown is "your favourite".
- Hard rules, each pinned by a test (slice 1):
  1. Adding, preparing or scoring a favourite never sets `instruments.is_watchlisted`, never edits `Strategy.symbols`, and never
     adds an instrument to `brain_universe_live`, `scan_stocks`, `eligible_instruments`, `h05_service` or the research jobs.
     Test: add a favourite, then assert each of those functions returns the same list as before.
  2. `tracker` rows never enter a scan's universe (ledger rule); favourites do not shift `v1_scan` or `brain` rows.
  3. A favourite is never shown a "rank among today's ideas": that rank (`watchlistRules.ts:47-55`) exists only for stocks in
     the brain's run. A favourite shows an absolute score band only, with its date and model.
  4. Extra candles for an extra instrument are harmless to experiments: sealed lists name their stocks; breadth and
     market context load by `is_watchlisted` (`ml/market_context.py:158`), not by "has candles". A test pins that.
  5. A stock that is both a favourite and in Discover shows the Brain's read (Discover wins), with the tracker score as
     the secondary line; the two are labelled, never merged.

### 3.6 What score, model and horizon is shown, and when

- Shown only when state = `analyzed`: score (the model's stored number, "raw score" in the detail view), model name and
  version, score date, horizon from the ledger row's `horizon_days`, and the reasons that exist (`note`). When the ledger
  has `horizon_days = None` the card says "horizon not recorded" rather than guess (`IDENTITY-READ-API.md:87-89`).
- Model fit: today one large-cap reference model scores every favourite (`held_read.py:257`), including a mid-cap such as
  Kalyan, and no per-stock size group exists. The honest rule for v1 of this feature: the card says "scored by the
  <large-cap reference> model; it was not trained specifically for this company" whenever the stock is not in that model's own
  universe. Whether to show such a score at all, or show "unsupported", is **D2**. Recommended: show it with that
  caveat in the detail view only, hide the number from the list row, and never show a trade word.
- A favourite never shows TRADE/BUY/WATCH wording from the Brain's vocabulary on its tracker score. Words for tracker scores
  are descriptive ("score 62, strong band"), using the existing band (`score_history`, strong|easing|weak).
- Plan: Free sees the number only for sizes the plan allows (`allowed_cap_tiers`, `core/plans.py:93-97`); where size is
  unknown the stock is treated as outside the plan and shows "Available on Pro" (never silently hidden).

### 3.7 Plan limits (#335)

- Replace the constant `MAX_ITEMS = 50` (`my_watchlist.py:38`) by a plan limit `favourites` read through the #335
  registry (`core/capabilities.py`), enforced in `add_stock`. Defaults: Pro = 50 (today's value), Free = proposed 10 (D5).
- Existing favourites are preserved when a limit is lowered: the person keeps all of them, can read them, cannot add more
  until under the limit; the error says exactly that ("Your plan allows 10. You have 14. Remove 5 to add one.").
- The shared daily preparation cap (3.4) is not a per-plan limit; it protects the data source.
- UI hides, backend enforces (the #335 rule): the API returns 403/409 with a plain reason, the screen only mirrors it.

### 3.8 Changes, notifications and re-adding

- State changes worth telling the person: waiting -> analyzed, analyzed -> stale/provider failure, band change of 20 points
  or more. Source is the ledger (revisions are append-only), so a change list is a read, not a new store. Delivery goes
  through the existing digest channel (`screen_digest`, `core/plans.py:151`) in a later slice; out of scope for slices 1 to 3.
- Re-adding currently overwrites `added_at` (`my_watchlist.py:219-221`), which also resets "since you added" in the tracker.
  #330 asks for immutable snapshots. Proposed: slice 1 keeps today's behaviour (no migration) and records the
  conflict as D6; the real fix is an append-only "added" event that #330 owns.

### 3.9 If the person holds the stock (#381)

Holding data is already on the same row (`buy_price`, `quantity`, `held_state`, `my_watchlist.py:240-264`, Groww sync). #381's
holding card consumes the row; this feature only supplies the score and state. No new coupling and no execution link.

## 4. Safety

- Adding a favourite never means BUY: no trade word on tracker scores, no entry in any signal table, no `is_watchlisted`.
- No order path: no call to broker order APIs; the preparation job only reads candles (`kite_broker.get_historical_data`).
- v1 trading path untouched: no edit to `services/engine.py`, `risk.py`, `limits.py`, `strategies/*`, `ml/predict.py`
  or any file in `trial_freeze.json`; verified by the freeze test staying green.
- The brain stays read-only and pure: no brain module, run, or `DatedReader` change. Favourites feed no brain input.
- Paper mode and risk limits unchanged. No new secrets, no new external provider (Kite is the current source).
- Privacy: the shared preparation table has no user id; one person's list is never visible to another; the text a
  second user sees for a shared stock is identical and reveals nothing about who else follows it.
- Fail safe: any error means a state with no score, never a made-up one (`score_tracked_stocks` already never raises).

## 5. Slicing plan

Each slice is a separate small PR on its own branch; tests are focused (risk-based testing rule).

**Slice 1: truthful states, read only (no migration, no new data fetching).**
- Files: new `services/favourite_state.py` (pure function plus one batch reader), `api/v1/endpoints/my_watchlist.py`
  (index/ETF-kind refusal on add and search, IntegrityError handling on concurrent first add, `favourite` block on
  `GET /me/watchlist/tracker`), `services/held_read.py` (reasons into the ledger `note`), frontend `WatchlistNew.tsx`,
  `watchlistRules.ts`, `api/types.ts`.
- Tests: each state with a fixture; index refused; concurrent add returns the same row; separation test (3.5 rule 1 and 4:
  universes unchanged after an add); account isolation.
- Depends on: #389 phase 1 and `secid01` (both on main). Needs `secid01` applied to production (existing #389 decision 4).

**Slice 2: data preparation for favourites (needs D1 migration approval).**
- Files: new Alembic migration for `favourite_prep_attempts` (owner-approved, after backup), new `services/favourite_prep.py`,
  `workers/jobs.py` (nightly top-up added next to `_ingest_groww_held`, plus the 10-minute job), `workers/scheduler.py`.
- Tests: two users and one stock = one fetch; N-per-run and M-per-day caps; failure recording and backoff; advisory lock;
  `is_watchlisted` untouched; a Kite-not-logged-in run records the reason and sends no alert.
- Depends on: slice 1; D1, D4.

**Slice 3: plan limit and entitlement (#335).**
- Files: `core/plans.py` or the registry entry for `favourites`, `my_watchlist.py` enforcement, small admin plan-map display.
- Tests: plan x limit matrix; lowering a limit keeps existing favourites; Free size rule shows "Available on Pro".
- Depends on: #335 registry on main, D5.

**Slice 4: model-fit state and scoring right after preparation.**
- Files: `held_read.py` (model fit label, optional single-stock scoring call), `favourite_state.py` (`unsupported_model`).
- Tests: a stock outside the model's universe never shows a bare score; a re-run writes no second ledger row.
- Depends on: slice 2, D2, and #377 (the model identity shown must be the one that produced the score).

**Slice 5 (later, optional): change notices.** Digest lines for state and band changes via `screen_digest`. Depends on slice 4,
#310 and the owner's notification choices. Not required for the #382 acceptance list.

Migration list (owner decisions): D1 only (slice 2). Slices 1, 3, 4 and 5 need none.

## 6. Conflicts, dependencies, numbered owner decisions

**With #389**
- Dependency: `resolve`/`consumers`/`ledger` read API and `secid01` on `user_watchlist_items`. Fill-on-add of `security_id` is
  an UPDATE of an existing column, not new schema, but it starts writing a column nobody reads yet; #389 owns that call.
- Ledger coverage: the ledger keys `tracker` rows by security. A favourite with no resolved `security_id` has no ledger
  row until the backfill links it (`identity/writer.py:176`), so its state is `identity_pending` and score stays hidden.
  Confirm with the #389 session that the backfill covers instruments added to favourites after its first run.
- ISIN: only Groww holdings supply ISINs today (#389 decision 3), so Kalyan resolves by symbol history, not ISIN.
- #389 decision 8 (#414 tenant-isolation tests before IDs reach customer screens): this design keeps `security_id` out of responses.
- Prod: `identity01...signalkey01` and `secid01` are approved to ship together, not deployed per the issue; state 2 stays "pending"
  in prod until then (not verified on production).

**With #388 (Groww Tracker, `groww_held_symbols` and `score_tracked_stocks`)**
- Same tables and same scoring hook, so slice 1 edits `held_read.py` which the Groww branch also touches. Merge order matters:
  land #388's open work first or rebase slice 1 on it.
- #388 notes its own migration also builds on `signalkey01`: whichever of #388, `secid01` and D1's migration merges later must be
  re-pointed to the then-current head.
- Today `score_tracked_stocks` already serves manual favourites by accident of its query. Slice 1 makes that explicit and
  documents it so a later Groww-only refactor does not remove it.

**Open owner decisions (recommendations in bold)**
1. **D1** Approve one small migration `favourite_prep_attempts` (shared, no user data) so provider failure can be shown truthfully. **Yes.** Alternative: no table, state 4 cannot be shown.
2. **D2** Stocks outside the reference model's own universe (for example Kalyan): **show the score in the detail view with a clear "not trained for this company" note, hide it from the list row**, versus show "not supported" and no number.
3. **D3** SME stocks and ETFs (typed EQ, indistinguishable today): **allow, let them end in "insufficient history"/"no model"**, versus block with a reference list.
4. **D4** Shared data-source quotas: **5 stocks per run, 100 new stocks per day**; confirm or change.
5. **D5** Free-plan favourites limit: **10** (Pro stays 50), existing lists preserved if lowered.
6. **D6** Re-adding keeps today's behaviour (resets "since you added") until #330 owns an append-only added event. **Agree.**
7. **D7** Should a customer's add call create the identity record when none exists (writer from the request path), or wait for the admin backfill? **Wait for the backfill** (keeps #389's rule that writers are admin-only).
8. **D8** Optional immediate scoring after first preparation (slice 4) or only the nightly scan: **nightly only at first**.
