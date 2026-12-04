# Feature 5 Paper Portfolio Simulation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the 100-portfolio simulation measure the customer-facing Brain policy fairly (Momentum vs Model-only vs Brain-filtered) with one execution engine, the real M00–M17 Brain, honest market modes and provenance, and a local dry run, before any storage change.

**Architecture:** The simulation ledger becomes steppable one session at a time. The Brain-filtered group drives `brain/pit_replay`'s point-in-time Brain each day against that ledger's own account (adapter), with account-independent module outputs cached per day. Model-only and Brain-filtered read the same stored predictions of one named model. Market modes come from `brain/market_mode_history` (recorded → derived → unknown = no new buys).

**Tech Stack:** Python 3.12, SQLAlchemy, pytest, existing `swing_trade_ml.simulation` and `swing_trade_ml.brain` packages.

**Spec:** `docs/superpowers/specs/2026-12-04-feature5-paper-portfolios-requirements.md` (approved, = #284 body)

## Global Constraints

- No percentage changes anywhere. P1 numbers are READ from `brain/modules/m08_decide/policy.py` `DEFAULT_POLICY` (0.08 / 0.04 / 0.05 / 15).
- Never edit a file listed in `backend/tests/trial_freeze.json` (includes M07, M08, `brain/market_mode.py`).
- Never write to `horizon_records`, `positions`, `orders`, `signals`, `ml_models`, customer reports, production settings.
- No new migration in Tasks 1–7. Task 8 (storage) and Task 9 (page) wait for the owner's migration approval.
- Market mode never defaults to NORMAL for the Brain-filtered group. Unknown session = absent from the mapping = NO_NEW_TRADES (ledger rule).
- Every timestamp is real; never inferred. IST dates via `.astimezone(IST).date()`.
- Tests: `backend/.venv/Scripts/python.exe -m pytest` with `env -u API_KEY -u DATABASE_URL -u JWT_SECRET_KEY -u TRADING_MODE`; DB tests need Docker Postgres and the per-worktree test DB.
- `ruff format` / `ruff check` only the files you touched.
- Acceptance never depends on simulated profit.

## Review Focus

- A stock held by a portfolio but outside the declared universe: Brain still reviews the holding (M08) and the cache key includes it; test in Task 6.
- A day with no stored predictions for the named model: Model-only and Brain-filtered both buy nothing and the day is recorded unavailable, never filled from another model; test in Task 5.
- A run window starting on or before the model's `train_end` (IST date): refused before any work; test in Task 5.
- Two portfolios with identical holdings symbols but different cash: shared-module cache hit is allowed, M07 outcome differs; test in Task 6.
- A recorded banner that disagrees with the replayed Brain's own banner: the recorded one governs buys, the disagreement is counted; test in Task 4/6.

---

### Task 1: Validation account on setup-19 with a lifecycle fixture

**Files:**
- Modify: `backend/src/swing_trade_ml/simulation/identity.py:31` (`VALIDATION_USES_SETUP`)
- Test: `backend/tests/test_simulation_identity.py`, `backend/tests/test_simulation_ledger.py` (extend)

**Interfaces:** Produces `VALIDATION_USES_SETUP == "setup-19"` (₹10,00,000, start offset 0).

- [ ] Step 1: failing tests: `test_validation_uses_setup_19` (persona's setup is setup-19, balance 1_000_000, offset 0, `counts_in_comparison` False); `test_validation_lifecycle_on_fixture`: deterministic fixture bars + picks for the validation spec under `TradingRules.brain_plan()` (Task 2; until then `plan_15d()` shape) that produce, in order: one block (a pick refused, e.g. already held or sector), one buy at next open, one `half_out` exit, one final exit (`target` or `stop` or `horizon`). Assert each record type and reason.
- [ ] Step 2: run, expect FAIL.
- [ ] Step 3: change the constant; fix any test pinning setup-01.
- [ ] Step 4: run identity, cohorts, ledger, store tests: PASS (`compare_by_policy` / `performance_by_policy` still exclude validation).
- [ ] Step 5: commit `Simulation: validation account on setup-19 with lifecycle fixture (#284)`.

### Task 2: `brain-plan` rule read from DEFAULT_POLICY (G1, G3 test)

**Files:**
- Modify: `backend/src/swing_trade_ml/simulation/rules.py` (DEFINITIONS, `TradingRules.brain_plan`)
- Modify: `backend/src/swing_trade_ml/simulation/runner.py:131` `rules_for` accepts `"brain-plan"` / `"brain-plan:v1"`
- Test: `backend/tests/test_simulation_rule_versions.py` (extend)

**Interfaces:** Produces `RULE_BRAIN_PLAN = "brain-plan:v1"`; `TradingRules.brain_plan() -> TradingRules` with target/stop/half_out/horizon_sessions = `DEFAULT_POLICY.target_pct/stop_pct/first_target_pct/horizon_days`, `horizon_label="15D"`, `research_only` False.

- [ ] Step 1: failing tests: `test_brain_plan_reads_default_policy` (each field `==` DEFAULT_POLICY's, compared to the object, not literals); `test_replay_scoring_equals_default_policy` (`replay_scoring.TARGET/STOP/HALF_OUT/HORIZON_BARS` vs DEFAULT_POLICY); `test_brain_plan_not_research_only`; `test_brain_plan_cannot_be_loosened` (target 0.09 raises `RuleLoosened`); `test_rules_for_brain_plan`; `test_15d_research_rule_unchanged` (still research_only).
- [ ] Step 2: FAIL. Step 3: implement (DEFINITIONS entry built from DEFAULT_POLICY at import; no literal). Note in docstring: live half-out follows the strategy `ExitPolicy` default (`ML_FIRST_TARGET_PCT`), on at every account size; the ladder's `scale_out_enabled` is display-only. Live time stop is 30 calendar days; replays use 15 sessions (recorded limitation).
- [ ] Step 4: PASS plus existing rule tests. Step 5: commit `Simulation: brain-plan rule read from the Brain's DEFAULT_POLICY (#284 G1)`.

### Task 3: Steppable ledger (one engine, G4 groundwork)

**Files:**
- Modify: `backend/src/swing_trade_ml/simulation/ledger.py` (extract from `run_portfolio`)
- Test: `backend/tests/test_simulation_ledger.py` (extend)

**Interfaces:** Produces
- `class PortfolioStepper(spec, sessions, bars, rules, *, liquidity=None, cap_tiers=None, avoid=None)`
- `PortfolioStepper.step(picks: Sequence[Candidate], decided_on: str, mode: str | None) -> SessionRecord | None` (advances one session; `None` before `start_offset`; `mode=None` = NORMAL listed as not applied)
- read-only properties `cash: float`, `equity: float`, `peak: float`, `last_session: str | None`, `open_positions() -> tuple[OpenPosition, ...]` (security_id, symbol, qty, fill, stop_px, target_px, half_done, entry_session, last_close, sector)
- `refusal(cand: Candidate, cash_left: float, mode: str) -> tuple[str | None, int]` (reason code or None, qty) using exactly the checks `step` applies
- `ledger() -> PortfolioLedger`
- `run_portfolio` becomes a loop over `PortfolioStepper` with identical output.

- [ ] Step 1: failing test `test_stepper_equals_run_portfolio` over existing fixtures (all policies, with and without modes/liquidity/tiers/avoid): record-by-record equality; `test_refusal_matches_step_blocks` (a candidate refused by `refusal` is blocked with the same reason by `step`).
- [ ] Step 2: FAIL. Step 3: refactor (behaviour-preserving; no rule change).
- [ ] Step 4: entire `test_simulation_*.py` + `test_5d_flow_scenarios_356.py` PASS unchanged. Step 5: commit `Simulation: steppable ledger, same results (#284 G4)`.

### Task 4: Market modes with provenance (G5)

**Files:**
- Create: `backend/src/swing_trade_ml/simulation/modes.py`
- Test: `backend/tests/test_simulation_modes.py`

**Interfaces:** Produces `@dataclass(frozen=True) class ModeHistory: modes: dict[str, str]; sources: dict[str, str]` (session ISO → mode; source ∈ `recorded|derived|unknown`; unknown sessions absent from `modes`) and `def modes_for_sessions(db, sessions: Sequence[str], *, derive: bool = True) -> ModeHistory` built on `market_mode_history.history_for`; `ModeHistory.counts() -> dict[str, int]`; `ModeHistory.limitations() -> tuple[str, ...]` (= `DERIVED_LIMITS` when any derived day).

- [ ] Step 1: failing tests (DB: seed `brain_runs` rows): recorded wins over derived; derived labelled; no recorded and derive fails → `unknown`, absent from `modes`; `derive=False` → no derived; counts add up to session count.
- [ ] Step 2: FAIL. Step 3: implement (read-only; no new table). Step 4: PASS. Step 5: commit `Simulation: market modes with recorded/derived/unknown source (#284 G5)`.

### Task 5: Direct prediction reader, leakage guard, provenance (G6, G7, G8)

**Files:**
- Create: `backend/src/swing_trade_ml/simulation/predictions.py`
- Test: `backend/tests/test_simulation_predictions.py`

**Interfaces:** Produces
- `PROVENANCE = ("original_stored", "unverified", "post_training_replay", "reconstructed", "forward_paper")`
- `@dataclass(frozen=True) class ModelInfo: id, name, version, role, prediction_horizon_days, train_end: date | None`
- `@dataclass(frozen=True) class StoredScore: security_id, symbol, session: str, score: float, prediction_id: int, input_cutoff: datetime, provenance: str`
- `class TrainingLeakError(ValueError)`; `class ModelAmbiguousError(ValueError)`
- `def resolve_model(db, model: ModelRef) -> ModelInfo` (exactly one `ml_models` row, else raise; role recorded, not filtered: `prod` allowed here only)
- `def check_cutoff(info: ModelInfo, first_session: date) -> None` (raises when `train_end` is None or `first_session <= train_end` IST date)
- `def read_scores(db, info: ModelInfo, sessions: Sequence[str], universe: Sequence[int]) -> dict[str, dict[int, StoredScore]]` (reads `predictions` by `model_id` and instrument→security via `services/identity`; session = `ts.astimezone(IST).date()`; one row per stock/session, duplicates raise; missing = absent)
- `def classify(db, score: StoredScore, info: ModelInfo) -> str`: `original_stored` only if a live `signals` row proves this exact prediction (same instrument, same session, model name/version, score match to 1e-9, created after input cutoff); else `unverified`. A Brain run timestamp alone never qualifies.

- [ ] Step 1: failing tests: window touching train_end refused; `train_end` None refused; `prod` model readable; two stored rows same stock/session raise; missing day absent (not filled from another model); unproven row → `unverified`; proven row → `original_stored`; brain_runs timestamp alone → still `unverified`; tables `horizon_records`, `ml_models` row counts unchanged after read.
- [ ] Step 2: FAIL. Step 3: implement (read only). Step 4: PASS. Step 5: commit `Simulation: read named model's stored predictions with cutoff guard and provenance (#284 G6-G8)`.

### Task 6: Brain-filtered group on the real Brain (G2, G3)

**Files:**
- Create: `backend/src/swing_trade_ml/simulation/brain_group.py`
- Test: `backend/tests/test_simulation_brain_group.py`

**Interfaces:** Consumes Task 3 `PortfolioStepper`, Task 5 `StoredScore`, `pit_replay.PointInTimeReader`, `pit_replay.pit_registry`, `pit_replay.execute_with_holdings`, `pit_replay.record_from`. Produces
- `class LedgerAccount` (the `pit_replay.SimAccount` interface: `as_of`, `holdings()`, `numbers()`, `risk_account()`, `check(cand, cash_left)`) over a `PortfolioStepper`
- `class RunScoresReader(PointInTimeReader)`: `model_probability(symbol)` returns the run's `StoredScore` for that day (same scores Model-only uses), None when absent
- `SHARED_MODULES = frozenset({"M01","M02","M04","M05","M09","M10","M11","M12","M13"})`; `def cached_registry(cache: dict) -> ModuleRegistry` wrapping only SHARED_MODULES; cache key `(session, module_id, frozenset(held symbols))`
- `def brain_day(db, session: str, account: LedgerAccount, scores, *, registry, modes) -> BrainDay` (`BrainDay`: approved TRADE candidates in order, held-back ideas with Brain reason, replayed banner, dropped modules)
- `def model_only_candidates(scores_for_day, buy_level: float) -> list[Candidate]` (≥ buy level, best first; buy level read from the same source the live reader uses)
- `def run_brain_portfolio(db, spec, sessions, bars, scores, modes: ModeHistory, rules, ...) -> tuple[PortfolioLedger, list[BrainDay]]`

- [ ] Step 1: failing tests: `test_shared_modules_ignore_account_numbers` (each SHARED module: two accounts with the same held symbols, different cash/qty → identical contribution); `test_m06_not_shared`; `test_brain_holds_back_what_model_only_buys` (fixture day: Model-only candidate list contains stock X; Brain-filtered blocks X with the Brain's reason); `test_same_picks_same_fills` (feeding identical candidates to Model-only and Brain portfolios gives identical fills); `test_held_stock_outside_universe_reviewed`; `test_recorded_banner_governs_disagreement_counted`; `test_no_frozen_file_changed` (reuse the trial_freeze hash test); `test_no_customer_tables_written`.
- [ ] Step 2: FAIL. Step 3: implement (no edit to pit_replay unless a tiny hook is unavoidable; prefer subclassing). Step 4: PASS + `test_pit_replay*` unchanged. Step 5: commit `Simulation: Brain-filtered group runs the real Brain on each portfolio (#284 G2-G3)`.

### Task 7: Runner wiring, one universe, local dry run (G9, criteria 1–16 in memory)

**Files:**
- Modify: `backend/src/swing_trade_ml/simulation/runner.py` (new `run_brain_plan(db, *, run_key, start, end, model, universe, rule_version, dry_run=True) -> DryRunReport`; CLI `--policy brain-plan|hz-rules-v1/5D`)
- Test: `backend/tests/test_simulation_runner.py` (extend)

**Interfaces:** `DryRunReport` (JSON-serialisable): run_key, policy version, model info, prediction horizon, holding period, window, provenance counts, mode source counts, per-policy figures (via `compare_by_policy`), blocks by reason, limitations list (spec section 9), integrity checks (cash+positions=equity, cash ≥ 0, re-run identical), isolation checks (row counts of customer tables before/after).

- [ ] Step 1: failing tests on fixture DB: all three groups share one declared universe; Momentum/Model-only get `market_modes=None` (listed not applied), Brain-filtered gets `ModeHistory.modes`; P1 run and P3 run produce separate reports and mixing raises `MixedRuleVersions`; re-run gives identical report; customer tables unchanged; validation excluded.
- [ ] Step 2: FAIL. Step 3: implement; nothing persisted (no migration) – report written to a local JSON path given by `--report`.
- [ ] Step 4: PASS. Step 5: local dry run of P1 and P3 on the local dev DB copy (labelled diagnostics), report summary posted to #284. Commit `Simulation: brain-plan and 5D runs, one universe, local dry-run report (#284)`.

### Task 8 (GATED: owner migration approval): storage fields (G10, criterion 20)

Add to `sim_runs`/`sim_days`/`sim_fills`/`sim_blocks`: policy version, prediction horizon, holding period, model id/version/role/train_end, provenance class, prediction id, market-mode source, limitations, Brain trace per portfolio-day, creation timestamps. New migration on `simulation01`. Stop and ask before writing it.

### Task 9 (after Task 8): Paper Trading Observatory (G12, criterion 17)

Admin-only page on the Brain Observatory pattern, reading `sim_*` through one read-only endpoint; contents per spec section 8. API test refuses non-admin.

### Task 10: Focused regression and final feature review

Full backend suite once, frontend `tsc` if Task 9 ran, independent review of the branch; update #284/#230, board and artifact.
