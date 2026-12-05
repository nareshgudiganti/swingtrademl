# Feature 5 requirements: paper portfolio simulation (#284, parent #230)

**Status:** APPROVED by the owner on 4 Dec 2026 (IST), with the final clarifications in section 0.
**Written:** 4 Dec 2026 (IST), against `origin/main` `0b9f0138`.
**Inputs:** owner decisions of 4 Dec 2026 (three review rounds), Feature 5 design page, code read on `main`, independent code check of the draft's claims.
**Effect:** this text is the body of #284; the verify tasks (#244, #245, #264) are checked against it.

## 0. Final owner clarifications (4 Dec 2026)

1. **Validation account = setup-19** (₹10,00,000, start day 0). Deterministic synthetic fixtures exercise the full virtual lifecycle: a blocked entry, a next-open buy, a partial (half) exit, and a final exit.
2. **G7:** a Brain run's timestamp alone never proves when a prediction was created. `original_stored` requires the exact prediction identity, model version, input cutoff, and a link to the original live signal.
3. **No fabricated history:** a historical prediction without sufficient provenance is labelled `unverified` or `reconstructed`. Timestamps are never invented.
4. **Future research records** capture a reliable creation timestamp and provenance. Any database change for this needs separate approval.
5. **Policies:** customer-facing Brain policy = primary run; 5D research policy = separate run. No percentage changes.
6. **Reuse** existing Brain replay, policy configuration, market-mode history and Observatory components. No unnecessary refactoring or duplicate implementations.
7. **Isolation:** all 100 accounts are isolated and virtual. No research record reaches customer-facing decisions or reports.
8. **Engineering acceptance** depends on correctness, reproducibility, isolation and traceability, never on whether simulated results are profitable.
9. **Tests:** reuse existing tests; add focused tests for the actual gaps only.
10. **Scope:** out-of-scope items unchanged. No new research, unnecessary tickets or expansion.

Small engineering decisions inside this scope do not need separate approval. Database migrations, frozen trial changes, scheduled job activation, production deployment and production simulation each still do.

---

## 1. Purpose

Show, on stored and then forward data, how the behaviour **the application currently presents to customers** would
have performed in paper portfolios. Compare it fairly with a plain model and a simple momentum rule under the same
money, days, fills, costs and limits.

This is a measurement of the existing product, not a policy search. No percentage changes. No new model research.

## 2. Terms (kept separate everywhere: code, storage, reports)

| Term | Meaning | Example |
|---|---|---|
| Prediction horizon | What the model was trained to forecast | Models 2/16/17: "+2% within 5 sessions" (`ml_models.prediction_horizon_days`, `target_return_pct`) |
| Holding period | The longest a position may stay open under a policy | 15 trading days (Brain plan), 5 sessions (5D research) |
| Trade management policy | Target, stop, half-out, holding period, sizing and exit order | `brain-plan` +8/−4/half at +5/15 days |
| Run | One simulation over one window, one policy version, one named model version | `run_key` in `sim_runs` |
| Group | How a portfolio picks stocks: Momentum, Model-only, Brain-filtered | |
| Setup | One starting balance + one start day | setup-19 = ₹10,00,000, start day 0 |
| Provenance class | Where a decision's inputs came from (section 4.7) | `original_stored`, `post_training_replay` |

## 3. The three existing policies

| # | Policy | Numbers | Source of truth | Owner approval | Role in Feature 5 |
|---|---|---|---|---|---|
| P1 | **Customer-facing Brain policy** | +8% target, −4% stop, half out at +5%, 15 trading days; 1% risk sizing; ladder limits | `brain/modules/m08_decide/policy.py` `DEFAULT_POLICY` (frozen), served to screens by `/config/trading-rules` (#416) | Settled 2026-09-14 (CLAUDE.md risk rules) | **Primary run** |
| P2 | Legacy v1 `ml_swing` policy | +2% target, −4% stop, plus trailing stop, 30-calendar-day stop, confidence exit | Server setting `ML_TARGET_RETURN_PCT=0.02` (code default 0.08), `services/execution.py` | 2026-10-20 "two horizons" decision | **Not simulated.** Documented only |
| P3 | 5D research policy | +2% target, −4% stop, no half-out, exit at close of session 5 | `core/research_config.py` `hz-rules-v1:5D`, `brain/horizons/policy.py` `h5-policy-v1` | 2026-10-30 "five-day first"; applied to the simulation 23 Nov (#321) | **Secondary run**, separately named and reported |

Facts to state on every report:
- The live Brain applies P1 (a 15-day plan) to a 5-session model score. That mismatch is part of what P1 is, and the
  simulation reproduces it. It does not fix it.
- `research_config` labels its 15-day rule "research only", although its numbers equal P1. Feature 5 must not use that
  research rule as P1. P1 is read from `DEFAULT_POLICY` and named `brain-plan:<version>`. The research label is not changed.
- 10D and 15D research rules stay research-only and are not part of Feature 5 runs.

## 4. Agreed architecture

### 4.1 Runs

- **Run P (primary):** policy P1. All 100 portfolios.
- **Run R (secondary):** policy P3. All 100 portfolios, its own `run_key`.
- One run = one policy version + one named model version + one window + one provenance class mix, recorded on the run row.
- A cohort comparison never mixes runs, policies, model versions or provenance classes (historical and forward are
  separate runs).

### 4.2 Portfolios (unchanged structure)

- 11 virtual balances (₹10K … ₹1Cr) × 3 start days (0, 2, 4 sessions) = 33 setups.
- Each setup runs once per group: 33 Momentum + 33 Model-only + 33 Brain-filtered = 99 compared portfolios.
- 1 validation portfolio, **moved from setup-01 to setup-19 (₹10,00,000, start day 0)**, Brain-filtered path,
  excluded from every comparison. Reason: at ₹10K, 1% risk sizing at a 4% stop gives min(50%, 25%) × ₹10,000 = ₹2,500,
  below the ₹4,000 minimum position (`services/limits.py`, `brain/portfolio_sim.entry_budget`), so every buy is refused.
  At ₹10L: min(10%, 25%) × ₹10,00,000 = ₹1,00,000; a DEFENSIVE half-size buy is ₹50,000, which clears the ₹40,000
  minimum, with 8 slots (sector cap and cash floor may still trim it).
- **Validation lifecycle is proved on synthetic fixtures**, not on market luck: a fixture series forces one buy at the
  next open, one half-out, one target or stop, and one holding-period exit, and the test checks each.

### 4.3 What differs between groups, and what must not

Same for all three groups within a run: policy version, named model version, declared stock universe per day, fill
rule (next session's open + slippage), costs, ladder limits, sector cap, 15% drawdown halt, cooldown, cash floor, one
execution engine (4.5).

| Step | Momentum | Model-only | Brain-filtered |
|---|---|---|---|
| Candidate source | 5 strongest 20-day risers at each close (`simulation/momentum.py`) | Named model's scores, ≥ buy level, best first | Full M00–M17 Brain via `pit_replay` |
| Brain market mode limits | No | No | Yes (NORMAL / DEFENSIVE / NO_NEW_TRADES, per 4.6) |
| Brain rules, modifiers, M07 risk gate, top 5 a day | No | No | Yes |
| Holding reviews (M08) | No | No | Yes, per portfolio |
| Exits | Policy only | Policy only | Policy + Brain holding actions where P1 allows them |

The table above becomes a test: on a fixture day where the Brain holds back a TRADE-scored stock, Model-only buys it
and Brain-filtered does not.

### 4.4 Brain reuse: one Brain, split into two layers

Reuse `brain/pit_replay.py` (whole Brain, point-in-time account, point-in-time M07 gate, next-open buys) and
`brain/market_mode_history.py`. No third Brain implementation. No edit to frozen files (`backend/tests/trial_freeze.json`
lists M07, M08 and `market_mode.py`); point-in-time pieces are passed in through the registry and reader, as
`pit_replay` already does.

Split each replayed day into (verified against module code on `0b9f0138`; no manifest declares account reads, they
happen inside `run()`):
- **Account-independent layer (once per day):** market (M10), learning (M09), and the per-stock values of data quality
  (M01), perception/snapshot (M02), situations (M04), memory (M05), sector (M11), stock (M12), news (M13). Inputs bounded
  by the day's `as_of`. Caveat: M01, M02, M04, M05, M11, M12 and M13 add the account's held symbols to the set of
  stocks they process (for example `m01_quality/module.py:47`). Their per-stock values do not depend on the account,
  but the stock set does, so the shared layer must cover the declared universe plus every symbol held by any portfolio
  that day, and each portfolio reads only its own stocks from it.
- **Portfolio-specific layer (once per portfolio per day):** account state (M03, `m03_state/module.py:44-45`),
  reasoning (M06, which drops held symbols from ideas, `m06_reason/module.py:115-116`), risk gate (M07, `:87-99`),
  decide (M08: idea words and holding reviews, `:74,128-142`), portfolio (M14), tracker (M15).

Rule: a module result may be shared across portfolios only if a test shows it reads no account data. Anything that
reads the account runs per portfolio.

### 4.5 One execution engine

Today there are two: `simulation/ledger.py` (persisted, `security_id`-keyed, rule-versioned) and
`brain/portfolio_sim.Book` (used by `pit_replay`). All three groups in a run must use the same engine for fills,
exits, costs and limits, and the Brain layer must read that same engine's account state each day. Which engine
survives is a plan decision; the requirement is one engine and identical execution assumptions.

### 4.6 Market mode provenance

Per day, in this order:
1. **recorded:** the banner of the live nightly run (`brain_runs.banner_mode`, via `mode_history`).
2. **derived:** M10's mode from data up to that day (`history_for`), labelled derived, with `DERIVED_LIMITS` attached.
3. **unknown:** no recorded or derived mode. Treated as NO_NEW_TRADES (no new buys, caution) and counted on reports.
   Never treated as NORMAL.

Recorded banners exist in the production database; a development copy may lack them. Every report shows the count of
recorded / derived / unknown days.

### 4.7 Historical integrity and provenance classes

Every decision row carries one class:

| Class | Meaning | Allowed as |
|---|---|---|
| `original_stored` | A prediction stored at the time by the live system, proven by exact prediction id, model version, input cutoff and a link to the original live signal (G7). A Brain run timestamp alone is not proof | Historical result |
| `unverified` | A stored prediction whose creation time or link cannot be proved. No timestamp is inferred | Historical result, labelled unverified |
| `post_training_replay` | A frozen model scored after its `train_end`, from data available on that day | Historical result, labelled replay |
| `reconstructed` | A decision rebuilt today (for example by an as-of model or a derived market mode) | Historical result, labelled reconstructed |
| `forward_paper` | Decided by the simulation on the day itself, after this feature goes live | Forward result |

Rules:
- No replay day on or before the named model's `train_end` (training-period leakage). The run refuses such a window.
- Before any replay: verify `train_end`, prediction timestamps (`predictions.ts`) and input availability for the window, and store the check result on the run.
- Never fabricate a missing record. A day without usable inputs is recorded as unavailable with the reason.
- A reconstructed decision is never displayed or counted as an original one.
- Next-open fills only. A fill that cannot happen (no open price, halted, refused by a limit) is recorded with its reason.
- Development database results are diagnostics, labelled as such, never validation evidence.

### 4.8 Research isolation

- Never writes to `horizon_records`, live `positions`/`orders`/`signals`, customer reports, `ml_models` roles or eligibility.
- Reads predictions of the named model directly into simulation storage (`sim_*`), recording model id, name, version,
  role and `train_end`.
- Production-marked (`prod`) models may be evaluated here only. This does not change global eligibility (`final` only),
  promote a model, change Feature 1 validation or change the live Brain.

## 5. Existing components to reuse

| Component | File | Reused for |
|---|---|---|
| 100 synthetic identities, mail block | `simulation/identity.py`, `roster_data.py` | Portfolios (validation key moves to setup-19) |
| Cohort matrix | `simulation/cohorts.py` | 33 setups × 3 groups + 1 |
| Daily ledger | `simulation/ledger.py` | Candidate execution engine |
| Idempotent store, 9 `sim_*` tables | `simulation/store.py`, `db/models/simulation.py` | Storage (fields added, see G10) |
| Runner | `simulation/runner.py` | Entry point (test DB only unless owner flag) |
| Momentum picks | `simulation/momentum.py` | Momentum group |
| Point-in-time Brain replay | `brain/pit_replay.py` | Brain-filtered group, Model-only variant logic |
| Market mode history | `brain/market_mode_history.py` | Market mode provenance |
| Brain policy | `brain/modules/m08_decide/policy.py` | P1 numbers (read only) |
| Ladder limits | `services/limits.py` | All groups |
| Costs and slippage | `services/costs.py` | All groups |
| Stock identity | `services/identity` | `security_id` everywhere |
| Brain Observatory page pattern | `services/brain_observatory`, its frontend page | Paper Trading Observatory |
| Existing simulation and replay tests | `tests/test_simulation_*.py`, `test_pit_replay*`, `test_5d_flow_scenarios_356.py` | Extended, not duplicated |

## 6. Remaining implementation gaps

| ID | Gap | Where |
|---|---|---|
| G1 | No simulation rule for P1. Rules only know `hz-rules-v1` (5D product; 10D/15D research). Need `brain-plan:<version>` read from `DEFAULT_POLICY`. Half-out: live gates it by the strategy's `ExitPolicy` (`services/exit_policy.py:51,163`, `execution.py:1708`), not by the ladder's `scale_out_enabled` (display only; `limits_for` takes the lower rung's value, so it is False below ₹1L). `portfolio_sim` always half-outs. The simulation must follow the Brain strategy's live `ExitPolicy` and state which. | `simulation/rules.py` |
| G2 | Brain-filtered buys the same stocks as Model-only (both buy every TRADE record). | `simulation/source.py` |
| G3 | `pit_replay` is one account with fixed capital ₹9,79,792 (`pit_replay.py:78`). Its exit numbers already derive from `DEFAULT_POLICY` through `replay_scoring.py:26-29`; the existing test pins literals only (`test_brain_observatory_baselines.py:200-212`), so add one direct comparison. Needs the two-layer split (4.4) and per-portfolio accounts. | `brain/pit_replay.py` |
| G4 | Two execution engines (ledger vs `portfolio_sim.Book`). | 4.5 |
| G5 | Runner passes no market modes, so every day is NORMAL. | `simulation/runner.py` |
| G6 | Picks come only from `horizon_records` (product table, `final` models only). Need a direct prediction reader into simulation storage. | `simulation/source.py` |
| G7 | `predictions` has no write-time column, so `original_stored` cannot be proved from that table alone. `original_stored` needs exact prediction id, model version, input cutoff and a link to the original live signal (`signals.created_at` has strategy, confidence, features but no model id; `brain_runs.started_at` alone is not proof). Rows that fail are `unverified` (or `post_training_replay` / `reconstructed` when re-scored); no timestamp is inferred. | `db/models/ml.py`, `trading.py`, `brain.py` (read only) |
| G8 | Training cutoffs of models 2/16/17 and the usable replay window not yet verified. | `ml_models.train_end` |
| G9 | Universe differs: Momentum takes a declared list; Brain reads today's watchlist (survivor bias). One declared universe per day for all groups; survivor bias recorded as a limitation. | runner, `pit_replay` |
| G10 | Storage lacks: policy version, prediction horizon, holding period, provenance class, market-mode provenance, replay limitations, per-portfolio Brain trace. Needs a migration (`simulation01` is not in production). | `db/models/simulation.py` |
| G11 | Validation key is setup-01; move to setup-19 and add the lifecycle fixture test. | `simulation/identity.py` |
| G12 | No results page. | new admin page |

## 7. Acceptance criteria (each pass/fail, proved by a test or a recorded run)

1. **Policy source:** Run P's target, stop, half-out and holding period equal `DEFAULT_POLICY`; a test fails if they drift. Run R's equal `hz-rules-v1:5D`. No percentage changed anywhere (diff check).
2. **No mixing:** storing or comparing two policies, model versions or provenance classes in one comparison is refused.
3. **Groups differ as specified:** the fixture day in 4.3 shows Model-only buying and Brain-filtered holding back, with the Brain's reason stored.
4. **Same execution:** given identical picks, all three groups produce identical fills, costs and exits (one engine).
5. **Brain reuse:** Brain-filtered decisions come from `pit_replay`'s Brain; no frozen file changes (`trial_freeze.json` hash check passes).
6. **Shared vs per-portfolio:** a test proves each shared module reads no account data; two portfolios with different holdings on the same day get different M07 outcomes where expected.
7. **Market mode:** each day is stored as recorded, derived or unknown; unknown days allow no new buys; no day is stored as NORMAL without a recorded or derived source.
8. **Leakage guard:** a window touching the model's `train_end` is refused; the cutoff check is stored on the run.
9. **Provenance:** every decision has a class; reconstructed rows are never shown or counted as original.
10. **Isolation:** after a run, `horizon_records`, `positions`, `orders`, `signals`, `ml_models` are unchanged (row counts and checksums).
11. **Ledger integrity:** per portfolio and day, cash + positions = equity; final cash = start − buys incl. costs + exit proceeds; cash never negative (existing #459 checks extended to Run P).
12. **Reproducible:** running the same run twice adds nothing; a changed past is refused (existing store behaviour).
13. **Isolation between portfolios:** one portfolio's fills never change another's cash or positions.
14. **Validation:** on deterministic fixtures the setup-19 validation portfolio shows a blocked entry, a next-open buy, a half exit and a final exit, and is absent from every comparison figure.
19. **Acceptance is not profit:** no criterion depends on a simulated return; a losing or zero-trade run that is correct, reproducible, isolated and traceable passes.
20. **Future provenance:** new research records carry a creation timestamp and provenance (storage change behind migration approval).
15. **Unavailable fills:** every blocked or unfillable pick is stored with its reason and shown on the page.
16. **Local dry run:** Run P and Run R complete on a local database copy; summary recorded on #284, labelled diagnostics.
17. **Observatory:** the page in section 8 renders for admin, is refused for non-admin (API test), and every figure traces to stored rows.
18. **Regression:** focused tests for touched modules plus one full backend regression at feature end (owner rule: one review + full regression per feature).

## 8. Paper Trading Observatory (admin only)

Built after criteria 1–16 pass. Reuses the Brain Observatory page pattern. No Reports hub redesign.

Shows:
- Run selector: policy version, model version, prediction horizon, holding period, window, historical or forward, data provenance mix.
- Three group comparison: daily equity lines, return, worst drawdown, completed trades, win rate, blocked decisions.
- Individual portfolio detail: daily equity, holdings, fills, exits, blocks with reasons.
- Trace from any fill to the decision, model version, policy version and provenance class.
- Market mode coverage (recorded / derived / unknown days).
- Limitations panel (section 9).

Statistics wording: groups are the comparison. The 3 start days are repeats of the same comparison. The 11 balances are
sizing and software scenarios, not independent experiments. Never say "100 experiments" or pool portfolios as
independent samples.

## 9. Replay limitations to record on every run

- M04 situation recognition is absent on derived market-mode days (a derived NORMAL may have been DEFENSIVE live).
- Regime deployable ceiling (`services/deployable.py`) is not simulated.
- The Brain's reserved slot and per-strategy slot share are not simulated.
- Historical watchlist membership is not available; today's list is used (survivor bias).
- Data corrected after a day is read as corrected.
- Shadow modules (M05, M06, M12 in production) use their fallbacks, as live.
- Liquidity, cap tier and avoid-list inputs: applied only where point-in-time data exists, otherwise listed as not applied.
- Development database: diagnostics only.

## 10. Required owner approvals (each separate)

1. This requirements draft.
2. Any database migration (storage fields in G10; applying `simulation01` and later migrations to production).
3. Running against a non-test database (runner flag).
4. A scheduled job for the forward paper simulation.
5. Production deployment.
6. A production simulation run.
7. Any change that turns out to need a frozen file, a risk limit or shared sizing code (then `review-risk` as well). None is expected.

## 11. Out of scope

- Legacy v1 bot changes, including #354 (stays parked until the trial ends).
- New policies, percentage changes, policy optimisation.
- New model research, model promotion, eligibility changes, Feature 1 validation changes.
- Mixed scenarios (#380), unified holdings architecture (#230 addendum), advanced reports / Reports hub (#265, #322).
- Live execution, real orders, frozen trial files, production configuration.
- New tickets beyond what approval of this draft authorises.

## 12. Order of work after approval

1. Replace #284's body with this text; re-point #244/#245/#264.
2. G1, G2, G3, G4, G5, G6 (policy rule, group difference, Brain split, one engine, market modes, direct predictions).
3. G7, G8, G9 (provenance rule, cutoff check, universe).
4. G10, G11 (storage fields: needs migration approval; validation key and fixture test).
5. Local dry run of Run P and Run R; verify ledger integrity, isolation, reproducibility (criteria 10–16).
6. G12 Observatory page.
7. Focused regression and final feature review.

## 13. Builder's calls (minor, settle in the plan)

- Which execution engine survives (4.5), as long as criteria 4 and 11 hold.
- Exact names of new fields and the run-level limitation format.
- Replay window length, after G8 shows the usable dates.
