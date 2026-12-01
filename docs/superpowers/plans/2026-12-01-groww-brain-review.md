# Groww holdings Brain review (#388 phase 2) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Once each weekday after the close, run the Brain's existing holdings check on the owner's Groww holdings, store the result outside all Brain run tables, and show the word and reason on each Groww Tracker row.

**Architecture:** A reader subclass outside `brain/` swaps the bot's positions for Groww holdings. The unchanged `brain.runner.execute` runs the "intraday" (holdings-only) steps inside a savepoint that is always rolled back. Only the holding decisions are copied into a new `groww_brain_reviews` table. A scheduler job runs it at 16:05 IST. The tracker endpoint attaches the latest review per row for the owner, and the page shows one extra line.

**Tech Stack:** FastAPI, SQLAlchemy 2, Alembic, APScheduler, pytest on Docker Postgres, React + TypeScript + Vitest, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-01-groww-brain-review-design.md`

**Branch / worktree:** `feature/388-groww-brain-review` in `D:/machine learning/groww-p2-wt`, stacked on `feature/388-groww-integration` (PR #562). Open its PR only after #562 merges, re-based on `main`.

## Global Constraints

- No file under `backend/src/swing_trade_ml/brain/` changes. Import from it only: `brain.runner.execute`, `brain.reader.DatedReader`, `brain.reader.IST`, `brain.service.load_modes`, `brain.module.REGISTRY`, `brain.contracts as c`, `brain.modules.m08_decide.policy.DEFAULT_POLICY`. Also `import swing_trade_ml.brain.modules  # noqa: F401` so the modules register.
- No row is written to `brain_runs`, `brain_decisions`, `feature_snapshots`, or any M04/M05/M09 store. No order, no Telegram, no change to `user_watchlist_items`.
- Owner only: the review is attached only when `principal.can_see_real_account and is_groww_owner(db, principal)` (the phase 1 check in `api/v1/endpoints/groww.py`).
- A stock the Brain did not judge is stored with `word = None` and the reason `"No Brain view yet: the Brain had no recent prices for this stock."`. Never a guessed word.
- Words are exactly `HOLD`, `MONITOR`, `REDUCE`, `EXIT` (`c.HoldingWord` values).
- Dates: market session = `as_of.astimezone(IST).date()`; buy date = `added_at.astimezone(IST).date()`.
- Tests run with `backend/.venv/Scripts/python.exe` (main checkout venv), a fresh DB `swing_trade_ml_grp2_test` and `env -u API_KEY -u JWT_SECRET_KEY -u TRADING_MODE`. Ruff-check only the touched files. Never run `ruff format` on whole files that were unformatted before, and no Prettier. `npx tsc --noEmit -p .` must be clean.
- The migration needs the owner's approval before it reaches `main`. Say so in the PR body.

## Review Focus

- The Brain run raises (DB error mid-run, a module bug): the job logs it, stores nothing for that day, and leaves earlier days and the tracker untouched. Pinned in Task 2 (`test_a_failed_brain_run_stores_nothing`).
- A held stock with no candles yet (just added by a sync): it gets a "No Brain view yet" row, not a missing row and not a word. Pinned in Task 2 (`test_a_stock_without_prices_gets_no_word`).
- Stale review: the last review is from an older session than the tracker's prices. The page shows the review's own date ("Brain, 28 Nov") so it is never read as today's. Pinned in Task 4 (`shows the review date`).
- Someone other than the owner (a tester or member) calls the tracker: no `brain_review` key at all. Pinned in Task 3 (`test_brain_review_is_owner_only`).
- The holding is removed or stops being held after the review: the old review is not shown on a re-added row with a different buy date. The endpoint shows a review only if its `item_id` matches and its `buy_date` equals the row's current buy date. Pinned in Task 3 (`test_review_for_an_older_buy_is_not_shown`).

---

### Task 1: Table and migration

**Files:**
- Create: `backend/src/swing_trade_ml/db/models/groww_review.py`
- Modify: `backend/src/swing_trade_ml/db/models/__init__.py` (import and `__all__`)
- Create: `backend/alembic/versions/20261201_1200_groww_brain_review.py` (`revision = "growwreview01"`, `down_revision = "growwsync01"`)
- Modify: `backend/tests/test_user_name_mobile.py::test_single_migration_head_and_parent` (head becomes `growwreview01`, parent `growwsync01`)
- Modify: `backend/tests/test_model_activation_guard.py` `PINNED_MIGRATIONS` add `"20261201_1200_groww_brain_review.py",  # Groww Brain review (#388 phase 2): no ml_models write`
- Test: `backend/tests/test_groww_brain_review.py`

**Interfaces:**
- Produces: `GrowwBrainReview` model, table `groww_brain_reviews`, columns:
  `id` int PK; `user_id` FK users CASCADE, indexed; `item_id` FK `user_watchlist_items.id` CASCADE; `symbol` String(64); `buy_date` Date; `session_date` Date; `word` String(12) nullable; `reasons` JSON (list of str, default `[]`); `market_mode` String(16) nullable (the run's banner mode value); `fell_back` JSON (list of step names whose fallback answered, default `[]`); `created_at` timestamptz default now. Unique constraint `uq_groww_brain_reviews_item_session` on (`item_id`, `session_date`).

- [ ] **Step 1: Write the failing test** `test_groww_brain_review_table_round_trips(db_session)`: insert a user, a tracker row and a `GrowwBrainReview(word="HOLD", reasons=["x"], session_date=date(2026,12,1), buy_date=date(2026,11,3), symbol="ABC")`; read it back; assert the fields; a second row with the same item and session raises `IntegrityError`.
- [ ] **Step 2: Run it**, expect FAIL (import error).
- [ ] **Step 3: Add the model and the migration.** Migration `upgrade()` creates the table and the unique constraint; `downgrade()` drops it.
- [ ] **Step 4: Run** the new test plus `tests/test_user_name_mobile.py tests/test_model_activation_guard.py`, expect PASS. Then the CI migration check from an empty DB: create `swing_trade_ml_grp2_mig` with the `timescaledb` and `pg_trgm` extensions, `alembic upgrade head`, then `PYTHONPATH=src python scripts/check_migrations.py`. Expect no missing tables. Drop that DB.
- [ ] **Step 5: Commit** `Groww: table for the daily Brain review of holdings (#388 phase 2)`.

### Task 2: The review service

**Files:**
- Create: `backend/src/swing_trade_ml/services/groww/brain_review.py`
- Test: `backend/tests/test_groww_brain_review.py`

**Interfaces:**
- Consumes: `GrowwBrainReview` (Task 1); `HELD` from `db/models/groww.py`; `UserWatchlistItem`, `UserWatchlistSale`.
- Produces:
  - `groww_holdings(db: Session, user_id: int) -> list[tuple[int, date, c.Holding]]`: one entry `(item_id, buy_date, holding)` per in-scope row (held, not removed, `buy_price > 0`, `quantity > 0`), ordered by symbol. `Holding(symbol, qty=int(quantity), avg_price=buy_price, stop=buy_price*(1-DEFAULT_POLICY.stop_pct), target=buy_price*(1+DEFAULT_POLICY.target_pct), scaled_out=<a UserWatchlistSale for this user and symbol with bought_on == buy_date exists>, opened_on=buy_date)`.
  - `class GrowwBookReader(DatedReader)`: `__init__(self, db, *, as_of, holdings: tuple[c.Holding, ...])` calls `super().__init__(db, as_of=as_of, live=True)`; `holdings(self, book) -> tuple[c.Holding, ...]` returns the given holdings; `portfolio_numbers(self, book) -> None`.
  - `review_holdings(db: Session, user_id: int, now: datetime | None = None) -> int`: rows written. Returns 0 and writes nothing when nothing is in scope.
  - `NO_VIEW_REASON = "No Brain view yet: the Brain had no recent prices for this stock."`

- [ ] **Step 1: Write the failing tests** (fixtures: a user, an `Instrument`, daily `Candle`s for about 260 sessions so the Brain's state steps have history, a held tracker row). Assertions:
  - `test_groww_holdings_builds_the_brain_view`: stop is `pytest.approx(100 * (1 - DEFAULT_POLICY.stop_pct))` for buy price 100, `opened_on` equals the IST buy date, `scaled_out` is False, then True after adding a sale with the same `bought_on`. A row with `held_state="not_held"`, a removed row and a row with `buy_price=None` are left out.
  - `test_review_stores_one_holding_word_per_row`: after `review_holdings`, one `GrowwBrainReview` for the row, `word in {"HOLD","MONITOR","REDUCE","EXIT"}`, `reasons` non-empty, `session_date` = the IST date of `now`.
  - `test_a_stop_below_price_gives_exit`: last close 90 with buy price 100 gives `word == "EXIT"` (the Brain's `stop_hit` rule).
  - `test_review_never_touches_brain_tables`: counts of `BrainRun`, `BrainDecision`, `FeatureSnapshot` are equal before and after; the tracker row's `quantity`, `buy_price` and `updated_at` are unchanged.
  - `test_same_session_rerun_replaces_and_older_days_stay`: run with `now` on 1 Dec twice, then on 2 Dec; expect 2 rows, the 1 Dec row id unchanged.
  - `test_a_stock_without_prices_gets_no_word`: a held row whose instrument has no candles gives `word is None` and `reasons == [NO_VIEW_REASON]`.
  - `test_a_failed_brain_run_stores_nothing`: monkeypatch `services.groww.brain_review.execute` to raise `RuntimeError`; `review_holdings` raises nothing, returns 0, and the table is unchanged (an earlier day's row survives).
  - `test_nothing_held_writes_nothing`: returns 0, no rows, and `execute` is not called (monkeypatch it to fail the test if called).
- [ ] **Step 2: Run them**, expect FAIL (module missing).
- [ ] **Step 3: Implement.** In `review_holdings`: build the holdings; build `c.RunRequest(run_id=f"groww-review-{uuid4().hex[:12]}", kind="intraday", as_of=now, universe=(), book="groww", live=True)`; run `execute(request, GrowwBookReader(...), REGISTRY, load_modes(db))` inside `sp = db.begin_nested()` and always call `sp.rollback()` in `finally`, so nothing the run touched can persist. On any exception, log `groww.brain_review.failed` with the error type only, and return 0. From `ctx.decisions`, take those with `kind == "holding"`. Per in-scope row, upsert on (`item_id`, `session_date`) with `pg_insert(...).on_conflict_do_update`. Fields: `word=decision.word.value` or `None`; `reasons=list(decision.reasons)` or `[NO_VIEW_REASON]`; `market_mode=ctx.banner.mode.value if ctx.banner else None`; `fell_back` = the trace steps with `module_id == "fallback"`. Then `db.commit()`.
- [ ] **Step 4: Run** `tests/test_groww_brain_review.py`, expect PASS. Then the related suites: `tests/test_groww_*.py tests/test_brain_service*.py tests/test_brain_runner*.py` (whichever exist), expect PASS.
- [ ] **Step 5: Commit** `Groww: Brain review of held stocks, stored apart from Brain runs (#388 phase 2)`.

### Task 3: Schedule and tracker endpoint

**Files:**
- Modify: `backend/src/swing_trade_ml/workers/jobs.py` (new `job_groww_brain_review()`, next to `job_groww_sync`)
- Modify: `backend/src/swing_trade_ml/workers/scheduler.py` (`add_groww_job` also registers `id="groww_brain_review"`, `CronTrigger(day_of_week=WEEKDAYS, hour=16, minute=5, timezone=IST)`)
- Modify: `backend/src/swing_trade_ml/api/v1/endpoints/my_watchlist.py::my_tracker`
- Test: `backend/tests/test_groww_brain_review.py`, plus the scheduler job-list test if one pins job ids (`grep -rn "groww_sync" backend/tests`)

**Interfaces:**
- Consumes: `review_holdings` (Task 2), `groww_sync.owner_user_id`, `groww_client.is_configured`.
- Produces: each tracker item gains `brain_review: {"word": str | None, "reasons": list[str], "session_date": "YYYY-MM-DD", "market_mode": str | None} | None` for the owner only. The key is absent for everyone else.

- [ ] **Step 1: Write the failing tests:**
  - `test_job_skips_when_groww_is_not_configured` and `test_job_reviews_the_owners_holdings` (monkeypatch `review_holdings` and record the user id).
  - `test_scheduler_registers_the_review_after_the_brain_run`: the job id is present with hour 16, minute 5.
  - `test_tracker_shows_the_latest_review_for_the_owner`: two stored days give the newer one.
  - `test_brain_review_is_owner_only`: a tester principal gets items without a `brain_review` key.
  - `test_review_for_an_older_buy_is_not_shown`: a stored review whose `buy_date` differs from the row's current buy date gives `brain_review is None`.
- [ ] **Step 2: Run them**, expect FAIL.
- [ ] **Step 3: Implement.** The job mirrors `job_groww_sync`: skip when not configured or no owner; never raises (`_report_error("groww_brain_review", _kind_only(exc))`). In `my_tracker`, for the owner only: one query for the latest review per `item_id` among the listed rows (`DISTINCT ON (item_id) ... ORDER BY item_id, session_date DESC`). Attach it when `buy_date == ist_date(r.added_at)`, else `None`.
- [ ] **Step 4: Run** the new tests and `tests/test_my_watchlist.py tests/test_groww_api.py tests/test_groww_integration.py tests/test_scheduler*.py`, expect PASS.
- [ ] **Step 5: Commit** `Groww: run the Brain review at 16:05 and show it on the tracker (#388 phase 2)`.

### Task 4: Tracker row line

**Files:**
- Modify: `frontend/src/api/types.ts` (the tracker item type gains `brain_review?: GrowwBrainReview | null` and the new `GrowwBrainReview` type)
- Modify: `frontend/src/trademind/pages/GrowwTracker.tsx` (one line under each row's advice)
- Test: `frontend/src/trademind/pages/growwTracker.test.tsx` (follow the file's existing render helpers)

**Interfaces:**
- Consumes: `brain_review` from Task 3; the word explanations in `frontend/src/trademind/vocab.ts` (`HOLD`, `MONITOR`, `REDUCE`, `EXIT` entries, `.text`).
- Produces: `data-testid="groww-brain-review"` on the line.

- [ ] **Step 1: Write the failing tests:**
  - `shows the Brain word and first reason`: text contains `Brain, 1 Dec: MONITOR` and the first reason.
  - `shows the review date`: a review dated 28 Nov shows `28 Nov`.
  - `says when the Brain has no view`: `word: null` shows `Brain: no view yet` and the stored reason.
  - `shows nothing without a review`: `brain_review` absent or null renders no `groww-brain-review` element.
  - `explains the word on tap`: the word has a `title` (or the file's existing tooltip pattern) equal to the `vocab.ts` text.
- [ ] **Step 2: Run** `npx vitest run src/trademind/pages/growwTracker.test.tsx`, expect FAIL.
- [ ] **Step 3: Implement** the line. Format: `Brain, {d MMM}: {WORD} — {reasons[0]}`. Style it as secondary text below the existing advice; the existing advice stays first and unchanged.
- [ ] **Step 4: Run** that test file, `npx vitest run`, and `npx tsc --noEmit -p .`. Expect all pass and tsc clean.
- [ ] **Step 5: Commit** `Groww: show the Brain review line on tracker rows (#388 phase 2)`.

### Task 5: Full regression and handoff

- [ ] **Step 1:** Run the full backend suite through the test queue on a fresh DB, then the browser suite (one after the other, never at the same time). Expect 0 failures. Re-run the 4 observatory or beginner_stock files on `swing_trade_ml_test` if they error on the database-name guard.
- [ ] **Step 2:** Run the `review-risk` skill as a check only. It should confirm that no sizing, stop, order or limit code changed. Record the result in the PR body.
- [ ] **Step 3:** Update `docs/ai/HANDOFF.md` and `docs/ai/DEV-QUEUE.md` in the main checkout (local only, never pushed) and `docs/status/feature-388.json`. Push the branch. After #562 merges, rebase on `main`, re-point `growwreview01` to the head of `main` at that time, and open the PR. The PR body states: migration approval needed, owner-only, no Brain tables written, no orders.
