# Pre-registration: #272 D1-A, mid-cap and small-cap 5D candidates with one consistent `obv_slope` (R4 envelope)

Written and committed **before any training or any outcome was looked at** (2026-12-03, IST). Experiment id `r4-d1a-5d-midsmall-obvconsistent-v1`.
Authority: owner decision D1 = Option A on #272 (3 Dec 2026), inside the owner-approved R4 research envelope (2026-11-25 00:57 IST, sign-off record of
`2026-11-14-5d-paper-trial-protocol-v1.md`). This uses 2 of the 3 remaining R4 candidate slots; 1 slot is left.
Nothing is registered, activated, promoted or deployed. No database is written. Models 2, 16 and 17 are untouched.
All results on the fixed lists are **selection-biased exploratory evidence**.

## The question

Models 16 (mid) and 17 (small) were trained on the old `obv_slope` (OBV-level denominator, full history) and have been scored since 2026-10-06 with the
volume-denominator formula on the newest 400 bars (#272). If we train mid-cap and small-cap models with ONE formula for training and scoring, do they
rank stocks better than the models as served, than every stock on the list, and than momentum five, and do their picks make money after costs?
The large-cap part is already answered by #219 candidate C2 (same formula, no edge).

## Fingerprints (machine copy: `2026-12-03-d1a-fingerprints.json`)

| Item | Value |
|---|---|
| Feature-set version | `r4-fs46-obvvol-v1`, fingerprint `88f82d613a34d489…` (46 names, formula text, recipe output on the model-card fixture) |
| Data snapshot sha256 | `d60fd0a8baa64af5…` (local dev DB `swing_trade_ml`, newest session 2026-09-07 IST; candles, NIFTY, VIX, breadth, sector frames of the 250 symbols) |
| Universe sha256 | mid `a0379bf40a82867b…` (148 symbols), small `55f35d2c0ad93ff3…` (102 symbols), lists in `r4_d1a.py` |
| 5D rule | `hz-rules-v1`, sha256 `3dab34cd06b5756b…` |
| Config sha256 | M `a35fd095d3c86015…`, S `4edc8ffc07eb5776…`, C1 mid `bb5349c0d3a467b1…`, C1 small `1608d743eead3fba…` |
| Code sha256 | per-file hashes (LF) of 14 files and combined `66996dc52874c6d6…`: the two new files `brain/lanes/r4_d1a.py`, `r4_d1a_run.py`, the #219 files, the reused h05 rule/verdict/protocol modules, `core/research_config.py`, `ml/model_card.py`, `ml/features.py`, `ml/market_context.py`, `ml/sector_map.py`, `ml/dataset.py` |

The runner refuses to start if any of the six keys differs from the JSON (`r4_d1a_run run --prereg`); `run_group` checks it again before any work.
Served-model artifacts are checked against the frozen sha256 (`633259b084da…` model 16, `75675a4e465c…` model 17) and their 46 saved input names must equal the feature set in
names and order, or the run stops.

## Candidates (2 of the 3 remaining R4 slots)

| Id | What | Training |
|---|---|---|
| M | LightGBM on the 46 inputs of model 16, volume-denominator `obv_slope` for training and scoring, trained on the pooled mid universe | walk-forward refit each run |
| S | LightGBM on the 46 inputs of model 17, same recipe, trained on the pooled small universe | walk-forward refit each run |

Hyperparameters are the ones verified in models 16/17 (identical to model 2): 400 trees, learning rate 0.05, depth 6, 31 leaves, subsample 0.8, colsample 0.8, min child 50,
L1 0.1, L2 0.1, balanced class weight, seed 42; determinism pinned (`deterministic`, row-wise, 4 threads); `StandardScaler` fitted on the training rows only. **No tuning. No other candidate is tried.**
Comparisons, never candidates: model 16 / model 17 **as served** (called C1 in the tables; their own 46 inputs from today's builder, so with the production formula),
momentum five, every scored stock, random five (200 draws, seed 7).

**`obv_slope`.** `obv.diff(10) / volume.rolling(20).mean()` (zero volume gives missing). It depends only on the last 30 bars, so the newest-400-bar serving window and the full
training history give the same number. This is verified in code (a test on synthetic data for all 46 inputs) and re-checked on real data in the run
(`window_equivalence`: 12 stocks, 5 bars each, last 400 bars versus full history, maximum relative difference reported). If that difference exceeds 1e-6 the results doc says so.
The 46 other inputs are built by the frozen `ml/features.py`, imported and never edited; the other 45 inputs were verified identical to the training-era code in #272.

## Universes (fixed from local data, survivors caveat)

Same method as #219 and the h05 lane (`h05_models.build_universe`): the symbol lists of the local active, paper, auto `ml_swing` strategies of the group
(strategy 4 `ml_swing_midcap`: 150 symbols; strategy 5 `ml_swing_smallcap`: 104; the large list, strategy 1, has no overlap). BLUESTARCO and JYOTHYLAB are in both the mid
and the small list, so under the h05 rule (no single right model) both are excluded: **mid 148, small 102**. These are today's lists, so every stock is a survivor; delisted
or demoted names are missing and results are selection-biased. Models 16/17 were trained on only 24 / 30 of these symbols (all inside the lists, except BLUESTARCO and JYOTHYLAB for model 17).

## Label, trade, costs (signed spec, unchanged)

* Model target (H-2b): close of market session 5 >= signal close x 1.02; missing session-5 candle = no label.
* Reference trade (H-2): `h05_rules.simulate_trade` with the group's slippage: entry at session-1 open, +2% / -4% from the entry fill, stop first, both-levels candle = stop, gaps at the open, else session-5 close.
* Costs per the h05 constants: slippage 10 / 20 / 25 bps per side (large / mid / small), taxes 11.9 / 10.4 bps, Rs 15.93 per sell, Rs 1,00,000 reference order, giving about 44 / 64 / 74 bps round trip. Mid and small use 20 and 25 bps. Stress (+30 bps per side, charges x2) is reported only.
* A stock whose price is above the Rs 1,00,000 reference order has UNRESOLVED trades (signed rule). They leave both the picks and the pool, count towards the 20% unresolved limit, and the results doc lists the symbols affected. Nothing is removed from the lists for this reason.

## Eligibility, selection, verdicts (as #219)

* One common scored pool per group for every candidate and comparison: in the group list, candle on the signal session, >= 220 bars, all 46 inputs finite.
* Top 5 by score, ties A-Z; repeat rule `h05_rules.repeat_blocked`, memory restarts each run. Matured day: >= 10 scored, >= 1 counted pick finished, pool finished.
* Per 60-session run: SELECTION (picks minus every scored stock, with the endpoint-label veto) and ECONOMIC (picks' own net), 90% block range (blocks 5, 2,000 draws, seed 7) via `h05_verdict.run_decision`; more than 20% unresolved counted picks = INCONCLUSIVE.
* Combined per verdict (the signed three-run rule): >= 2 runs PASS, none FAIL, pooled range wholly above 0 = PASS; pooled range wholly below 0 or >= 2 runs FAIL = FAIL; else INCONCLUSIVE.

## Windows (out-of-sample only)

| Window | Role | Definition |
|---|---|---|
| W_HELD | **Primary** | From the session after the served model's last training row + 5 + 5 sessions: model 16 last training row 2025-10-29 IST (registry train_end 2025-10-28 18:30 UTC), first signal 2025-11-14, 197 signal days; model 17 last row 2025-11-06 IST, first signal 2025-11-21, 192 signal days. **3 full runs of 60** (the signed three-run rule as written; the leftover sessions are reported, never judged). The served model's own split had no purge, and its metrics were seen in August, so it is "held out, not blind" |
| W_FULL | Secondary | Walk-forward from the first session on or after 2024-01-01, every full run of 60 (11 runs, 662 signal days). The served models are in-sample for most of it; their W_FULL figures are reported as contaminated, never as evidence |

M and S are refit at each run start on every labelled row with signal index <= run start - 5 - 5 - 1 (purge + embargo), expanding window.

## Pre-registered reading (set before any result)

* **Did the candidate rank better than every stock?** SELECTION verdict of the candidate in W_HELD. PASS only under the three-run rule; INCONCLUSIVE and FAIL both mean "not shown".
* **Did it beat the model as served / momentum?** Paired daily differences candidate minus C1 and candidate minus momentum with block ranges, in W_HELD (comparison only; never a verdict, never decides). "Beat" means the whole range is above 0.
* **Did it make money after costs?** ECONOMIC verdict in W_HELD, with stress reported.
* W_FULL is secondary and can never rescue a W_HELD result. A PASS is evidence for the owner, never an automatic promotion (signed rule H-11b). **A FAIL or INCONCLUSIVE is an acceptable, reportable outcome; no re-run, tuning, other threshold or extra candidate follows from it.**
* Break-even context stated in advance: under +2% / -4% the after-cost break-even hit rate is about 77% (mid) and 79% (small), so ECONOMIC is expected to be very hard; #219 found the average large-cap stock losing about 0.45% a trade.

## Acceptance checks for the results doc

1. A rerun on the same snapshot gives an identical `metrics_sha256` per group.
2. Out-of-sample only (a test checks every card's `train_end` precedes its run; C1 judged only on W_HELD).
3. After costs; stress reported.
4. SELECTION / ECONOMIC per run and combined with ranges, versus every scored stock, momentum five, model 16 / 17 as served, random five.
5. Sample sizes (days, picks, pool sizes, unresolved), the 400-bar equivalence check, limitations.

Artifacts (joblib plus model card per fit) go to a gitignored local folder and are not committed. Data access: read-only session (`default_transaction_read_only=on`) on the local dev DB; the local schema predates the
#389 migration, so the runner reads `instruments.security_id` as NULL (a SELECT-only shim in `r4_d1a_run.py`; no price, volume or row is affected).
