# M2 integration plan: unified stock intelligence (design only)

Written 8 Dec 2026 (IST) by DEV-02, against `main` `1361961e`. **Design only:** no code, no migration, no production
data. M2 implementation starts only after the master lead and the owner approve this plan. Each step below is a
separate, small PR with its own tests.

## Where we start: most of the foundation is already on main

| Area | What exists (verified in code) | Gap |
|---|---|---|
| **#389 unified identity** (closed) | `securities` table and `instruments.security_id`. Read helpers in `services/identity/*`. Adapters for every consumer key in `services/identity/consumers.py` (instrument, symbol, position, signal, Brain decision, horizon decision/outcome). Contract: `docs/architecture/STOCK-IDENTITY-CONTRACT.md`, `IDENTITY-READ-API.md`, ADR-004. | **#476:** watchlists still store symbol text; `user_watchlist_items.security_id` exists but is nullable and not filled everywhere. 2 type differences remain (`instruments.security_id`, `user_watchlist_items.security_id`: INTEGER in the database, BigInteger in the model). |
| **#390 lifecycle** (open) | S1–S6 merged (#748–#750 last): identity foundation, daily links (`services/identity/daily.py`), the read contract (`services/stock_intelligence.py`), screens. | Browser check, one combined regression run, the closure note. |
| **Shared intelligence API** | `GET` collection / detail / resolve in `api/v1/endpoints/ml.py` (lines ~633–710), backed by `stock_intelligence.collection/detail`. A fixed number of SQL statements per call; the three sources are never merged into one number. | Screens still read their own paths: the stock page headline (`brain_score_trail`), the held-position trail (`score_history`), watchlist predictions (`watchlist_prediction`). |
| **Daily score history** | Three trails: `services/score_history.py` (per held position, plus band alerts), `services/brain_score_trail.py` (the Brain's stored decisions), `services/identity/ledger.py` `history()` (the ledger). | Three answers to "what was this stock's score each day". |
| **Append-only score ledger** | `services/identity/ledger.py`: write-once; a changed value is a numbered revision with `supersedes_id`; the database refuses UPDATE and DELETE; a score that could not be produced becomes an explicit `missing` row. Writers: `brain/service.py` (**frozen**), `services/horizon_research_nightly.py`, `services/score_history.append_to_ledger`, admin backfill. | No single test proves that every scoring path writes exactly once per stock, session and horizon, with `missing` rows for the rest of the universe. |
| **Broker-neutral contracts** | Orders: `brokers/base.py` is the port (paper and live implement it). | Market data: `services/ingestion.py` (~line 487) calls `kite_broker.get_historical_data` directly. `kiteconnect` exception types are imported in `api/v1/endpoints/portfolio.py`, `services/ingest_report.py` and `services/real_orders.py`. |
| **Role-safe access** | Research horizons (10D, 15D) are hidden unless `principal.is_owner` (`include_research`, `ResearchHiddenError` mapped to an HTTP error). | No route-level role matrix for the intelligence routes (owner, admin, tester, customer; plans on and off). The intelligence is market-level, but `detail` also reads position provenance, so it needs a "no other user's data" test. |
| **Duplicated calculation paths** | (see the list in step M2-8) | Several copies of the same rule can drift apart. |

## Steps (proposed order; each one is a PR with tests first)

**M2-1. #390 closure (no new code).**
- Browser check of the S4–S6 screens on localhost.
- One combined regression run.
- Closure note on #390.
- Exit: #390 closed with evidence.

**M2-2. Identity type differences (the 2 left in the baseline).**
- Owner decision:
  - (a) **model-only:** declare `Integer` to match the database. No migration. The baseline drops to 0, and the
    `alembic check` CI step can become blocking (#422 plan step 3).
  - (b) **migration** to BIGINT.
- Recommend (a): the table holds hundreds of securities, not billions.

**M2-3. #476 watchlists keyed by stock ID.**
- Backfill `user_watchlist_items.security_id` through `identity.consumers.security_for_symbol`. This is a data
  migration, so it needs owner approval.
- Write it on every add. Read by ID with the symbol as a fallback.
- Report unresolved symbols, never drop them.
- Tests: rename, alias, unresolved.
- Separate small fix in the same issue: the Strategies screen stop label.

**M2-4. One score-history read.**
- Make `ledger.history()` the single source for "score by day" on every screen. The stock page headline trail and
  the held-position trail become views over the ledger, each filtered to its own source and model, and never mixed.
- `position_score_history` stays only as the alert-band store (`band_worsened`, `mark_alerted`) until the ledger
  carries held stocks every session. Then it retires.
- Parity test first: for fictional fixtures, the old trail and the ledger view give the same points.

**M2-5. Ledger coverage proof.**
- One test per writer:
  - exactly one row per (security, session, horizon, source, model, version);
  - a rerun with the same value is a no-op;
  - a changed value becomes a revision;
  - every followed stock not scored gets a `missing` row.
- `brain/service.py` is frozen: its writer is tested as it is. Any change to it needs freeze approval.

**M2-6. Screens on the shared API.**
- Move the stock page, watchlist and portfolio score reads to `stock_intelligence.detail` / `collection`.
- Remove the screen-specific reads once each screen matches.
- Frontend work goes to the UX lane; the backend contract is fixed by then.

**M2-7. Broker-neutral data contract.**
- Add a `MarketDataSource` port beside `brokers/base.py`: daily history, instruments, quotes.
- Add broker-neutral error types (`TokenExpired`, `RateLimited`, `Unavailable`).
- Kite implements the port inside the existing broker module. That file is not touched without the owner; this
  lane cannot read or edit it.
- `ingestion.py`, `ingest_report.py`, `real_orders.py` and `portfolio.py` depend on the port and the neutral errors,
  not on `kiteconnect`.
- Groww stays parked (owner, 5 Dec): the port only makes a second source possible later.
- Tests: a fake source drives ingestion end to end.

**M2-8. Remove duplicated calculation paths (parity test first, then delete).**
1. **Split detection:** `services/split_check.py` (used by `cli.py`) and `services/split_adjustment.py`. Keep
   `split_adjustment` and point the CLI at it.
2. **Score trails:** covered by M2-4.
3. **Brain sizing:**
   - the copies are `brain/modules/m07_risk/allocator.py` (**frozen**), `brain/portfolio_sim.py` and
     `brain/pit_replay.py`; each carries its own minimum-position and size logic;
   - first a parity test that runs all three on the same fictional accounts;
   - sharing one function needs freeze approval, because the allocator is frozen.
4. **Adjusted prices:** after #464 D1–D5, the Brain reads `services/adjusted_prices.py` only, with no second
   adjustment anywhere.

**M2-9. Role-safe access (with DEV-03).**
- A route matrix test for the 3 intelligence routes: every role, plans on and off, and research hidden for
  non-owners.
- Plus a test that `detail` never returns another user's positions.
- DEV-03 owns the security tests; this lane supplies the fixtures.

## Owner decisions this plan needs

| # | Decision | Recommendation |
|---|---|---|
| O1 | M2-2: Integer in the model (no migration) or a BIGINT migration | Integer, model-only |
| O2 | M2-3: approve the watchlist `security_id` backfill (data migration) | Approve |
| O3 | M2-7: approve the market-data port, including later wiring in the Kite module | Approve the port; Kite wiring as its own change |
| O4 | M2-8.3: freeze approval to share one sizing function with the allocator | After the parity test shows the copies agree |
| O5 | #464 D1–D5 (separate packet) | see `docs/design/464-part-b-adjusted-prices.md` |

## Not in M2

- New models, model activation, trading-rule changes.
- Groww (parked).
- Live trading.
- Any production read or write.
