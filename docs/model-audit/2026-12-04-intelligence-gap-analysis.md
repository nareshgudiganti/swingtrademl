# Intelligence gap analysis: market regime, cross-horizon disagreement, reliability, uncertainty, drift

Date: 2026-12-04 (IST). Read-only analysis for parent feature #218. Inspected `origin/main` at `d9505451`.
Nothing was run against production and no code or ticket was changed. Paths are under
`backend/src/swing_trade_ml/` unless they start with `docs/` or `frontend/`. Anything I could not confirm is
marked **(not confirmed)**. There is no `CODE-MAP.md` in the repository, so I located things from
`docs/architecture/CURRENT-STATE.md`, `docs/model-audit/` and by searching the code, then read the code itself.

In plain words: the system already measures a lot, but most of it is *reported* (weekly messages, command-line
reports, evidence files) and very little of it *changes a decision or reaches the customer screens*. That is by
design for a paper-trading trial, but it is the main gap in every area below.

---

## 1. Market regime intelligence

### What exists
- **M10 market judge** decides NORMAL / DEFENSIVE / NO NEW TRADES. It reuses v1's own regime table
  (`brain/modules/m10_market/judge.py:6-7`, `classify_deployable` at `services/deployable.py:90`), then adds foreign
  fund selling (`judge.py:61-65`, turns a plain "normal" market DEFENSIVE), a crash-day rule (NIFTY down 4% or VIX up
  30%, `judge.py:34-35, 160-170`) and a two-day confirmation before relaxing back to NORMAL (`judge.py:171-179`).
- **M03 market facts** (trend, volatility, breadth, VIX, FII 5-day total) are produced with no judgement
  (`judge.py:market_facts`, called by `brain/modules/m03_state/module.py:41`), so facts still exist when M10 is off.
- **M04 can only add caution**: `brain/market_mode.py:18-29` turns NORMAL into DEFENSIVE when a market situation
  suggests it. M07, M08, the fallback and the constitution all read that one function
  (`m07_risk/module.py:179`, `m08_decide/module.py:64`, `fallbacks.py:278`, `constitution.py:120`).
- **Bad-data fallbacks** all lean careful: missing NIFTY close gives NO NEW TRADES (`judge.py:152-156`); too little NIFTY
  history, missing breadth or missing VIX give DEFENSIVE (`judge.py:84-89, 103-119`); the fallback judge gives NO NEW
  TRADES with no breadth (`brain/fallbacks.py:104-110`); an unknown state becomes DEFENSIVE (`fallbacks.py:56`,
  `market_mode.py:20`). Stale data across more than 20% of stocks stops new trades
  (`m01_quality/quality.py:30, 165-168`). #488 (closed) fixed the silent-NORMAL case.
- **How regime feeds decisions and sizing**: in DEFENSIVE, M07 allows at most 2 new buys and halves size
  (`m07_risk/module.py:34-35`, `m07_risk/allocator.py:129-131, 183-185`). The mode is the banner the customer sees
  (`fallbacks.py:283-285`).
- **History**: every finished nightly run stores `brain_runs.banner_mode` (`db/models/brain.py:52`).
  `brain/market_mode_history.py` reads it back per IST day and, for days without a run, *derives* M10's mode from
  point-in-time data, labelled "recorded" or "derived" (`market_mode_history.py:45, 65, 87`). The weekly health check
  reports how many of the last days have a mode (`services/brain_weekly_health.py:~184-198`). Note: there is no table
  called `market_mode_history`; it is a read-only helper over `brain_runs`.

### Partial
- The regime is **one 3-way label for all horizons**. 5D, 10D and 15D all get the same DEFENSIVE rules.
- Regime is used for caution (fewer, smaller trades) but not to read or weight a **score** differently, and not for
  the model: `ml/features.py` has regime features, but nothing checks whether a model's hit rate differs by regime.
  The experiment tooling (`brain/walk_forward.py`, `brain/replay_report.py`) uses regime in places; I did not
  confirm a per-regime scoreboard anywhere customer-facing **(not confirmed)**.
- Derived days miss M04's extra caution and use today's watchlist for breadth (`market_mode_history.py:19-24`).

### Missing
- **Regime switching / profiles**: the settled 2026-09-28 decision (auto profile switch by regime plus manual pin)
  is **not in the code**. A search of `backend/src` for regime-switching or profile switching found nothing; it is
  parked in the v2 backlog (project memory). Treat as not built.
- No stored "how long has the market been in this mode" or "mode changed" event, and no per-regime hit-rate table.

### Why it matters by horizon
- **5D**: a mode flip inside the 5 days decides whether the exit is orderly; the two-day confirmation rule is slower
  than the horizon. **10D** (failed, deferred): nothing to protect now. **15D**: spans several regime changes, so a
  buy under NORMAL can sit through DEFENSIVE; there is no "regime changed since you bought" signal for holdings
  **(not confirmed for the holding words; M15 tracker only tracks price, `m15_tracker/track.py:12`)**.

### Smallest next step (reuses existing code)
Add a **per-regime hit-rate section to `brain/prediction_reliability.py`** by joining each scored day to
`market_mode_history.history_for` (already built, recorded/derived labelled). Read-only report, no decision change.
**Effort: 1.5-2 developer-days.** Optional follow-up: a "mode changed" line in the weekly health check from the same data (0.5 day).

### Existing issues
#488 closed (missing breadth/VIX); #672 closed (market modes recorded/derived/unknown). Nothing open covers
per-regime reliability or regime switching.

---

## 2. Cross-horizon disagreement

### What exists
- **Three independent workflows**: `brain/horizons/workflow.py` runs 5D, 10D and 15D separately per stock
  (`run_all_horizons`, `workflow.py:163-190`), each with its own policy (`horizons/policy.py:20`).
- **Horizon guard (#385)**: a score may decide a horizon only if its model was trained for that same horizon
  (`brain/horizons/guard.py:24-35`; used in `workflow.py:65-80`). A mismatch becomes "No decision for this horizon".
- **Records**: `horizon_records` stores decision, score, model and due session per stock/session/horizon
  (`db/models/horizon.py:39-72`); `horizon_ranks` stores where each score ranked in that day's cohort
  (`db/models/scan.py:73-93`), written by `services/scan_rank_writer.py` only when its switch is on.
- **#341 (closed)**: the Brain no longer shows a 5D score as a % chance of a 15D plan. The score carries its own
  horizon (`fallbacks.py:125-130, 157`) and the card says it is "a separate reading from this 15-day plan"
  (`brain/score_wording.py:26-33`, used at `m08_decide/engine.py:165`).
- **Lanes** (h05 for 5D; R4/D1A research lanes) keep separate verdicts per horizon and cap group
  (`brain/lanes/h05_verdict.py`).

### Partial
- The system is built so the horizons **never mix** (good), but that means they are also **never compared**.
- The nightly horizon-record writer is off unless `HORIZON_NIGHTLY_ENABLED` is set (`services/horizon_nightly.py:20`);
  its production value is **not verified**. Only the 5D model is wired into it (the module's own text reads only 5-session
  models, `horizon_nightly.py:6-8`); no live 10D or 15D score feeds the same table.
- `horizon_ranks` gives a per-horizon rank, so a same-day 5D rank vs 15D rank *could* be computed, but nothing does.

### Missing
- **No disagreement metric exists anywhere**: no stored field, no query, no screen. A search for "disagree" in
  `api/` and `services/` found only unrelated code comments. The one place the product says "signals disagree"
  (`m08_decide/rules.py:60-61`) is a single-opinion confidence test, not a comparison across horizons or models.
- 10D is deferred (`CURRENT-STATE.md`, Experiments table), so a three-way comparison is two-way (5D vs 15D) today.

### Why it matters by horizon
- **5D vs 15D** is the live pair. A stock the 5D model likes but the 15D lab/Brain does not (or the reverse) is exactly
  the case a beginner should hear about before buying. **10D**: no live signal, so no disagreement can be seen until
  one exists. **15D**: the Brain's 15-day plan is the one most likely to be paired with a differently-timed score.

### Smallest next step
A **read-only "horizon agreement" query** over `horizon_records` joined to `horizon_ranks` (same stock, same session):
agree / disagree / only one horizon scored, stored nowhere new at first (report in the weekly health check or an
Observatory line). **Effort: 1-1.5 developer-days** once both horizons have live records; **blocked** on a live
15D (or 10D) record source, which the deferral decisions currently rule out, so the first useful version is a
5D-vs-Brain-15D comparison from the Brain's stored decisions.

### Existing issues
#352 (horizon-specific scan and validation gates, open), #260 (daily scan and horizon rankings, open), #255
(scoreboard by horizon and cap group, open), #385 and #341 (closed). None asks for a disagreement measure.

---

## 3. Model reliability

### What exists
- **Calibration table**: `ml/calibration.py` buckets signals/predictions by confidence and compares to the real win
  rate (buckets `calibration.py:34-37`, `signal_calibration` `:132`, `prediction_calibration` `:171`), served at
  `GET /calibration` (`api/v1/endpoints/ml.py:512-535`) and shown in the Model Lab (`frontend/src/pages/ModelLab.tsx:24, 171-191`).
  Training also stores a reliability table (`ml/train.py:196`, `ml/calibrated_model.py:49`).
- **Honesty map (M06)**: an isotonic map that caps a score at what unseen days backed up
  (`brain/modules/m06_reason/trainer.py:125-162`, 20 days minimum `:55`), with plain lines such as "Capped: fewer than N days
  of evidence" (`m06_reason/module.py:53-61`).
- **Score evidence**: `brain/score_evidence.py` quotes a hit rate for a score band only if the model identity matches
  the model the evidence was measured on (`score_evidence.py:240-262`, fixed by #377) and at least 100 cases over 3
  windows (`:40-41`). It applies only to the 15-day +8%/-4% barrier question (`:42`).
- **Scoreboards and verdicts**: `brain/scoreboard.py` (top-5 vs every stock), the h05 PASS/FAIL/INCONCLUSIVE verdicts
  with block-bootstrap ranges (`brain/lanes/h05_verdict.py:1-30`, `h05_protocol.py:150`), `brain/prediction_reliability.py`
  (HEALTHY / WATCH / FAIL / INSUFFICIENT per horizon and source, never pooled, diagnostic only, `:1-12, 66-72`), model cards
  (`ml/model_card.py`).
- **Weekly reliability report job**: `job_weekly_reliability_report` runs Sundays 10:15 IST, writes a dated file and sends
  one Telegram line (`workers/jobs.py:1463-1480`, `workers/scheduler.py:479-485`).

### Partial
- Reliability states are **labels on a report**; by owner decision nothing may act on them
  (`prediction_reliability.py:7-10`).
- Score evidence is **one question only** (15D barrier). There is no equivalent for the 5D models (2, 16, 17) beyond
  the h05 lane verdict, which is INCONCLUSIVE until about 40 matured days (`CURRENT-STATE.md`).
- The calibration table is confidence-based and uses a fixed 0.55 floor (`calibration.py:34`), so 5D predictions below it are
  counted but not shown; per-horizon and per-cap splits are not confirmed in that endpoint **(not confirmed)**.
- The honesty map and evidence file are fitted once, not refreshed on a schedule; #616 (open) tracks model-score
  provenance.

### Missing
- No **per-regime**, per-horizon-and-cap reliability view in one place (#255 asks for the scoreboard half).
- No automatic **"this score band stopped being honest"** check: evidence is a static JSON file
  (`brain/score_evidence_barrier.json`) with no staleness date check **(not confirmed whether `generated_on` is ever tested)**.

### Why it matters by horizon
- **5D**: this is where the live evidence is thinnest (INCONCLUSIVE); customers must not read a 5D score as a chance, and the
  code enforces that. **10D**: failed, so the right reliability message is "no live 10D". **15D**: has the only
  quotable evidence, but it is a snapshot; if the model changes, the match check correctly drops it.

### Smallest next step
Wire the **existing** `score_evidence` identity check into the weekly health check so it says "evidence matches the
active model / does not" in one line. **Effort: 0.5 developer-day.** Then extend #255's scoreboard by horizon (existing issue).

### Existing issues
#255 (scoreboard by horizon and cap), #616 (scoring path and stored recipe), #377 (closed), #526 (open, below).

---

## 4. Uncertainty

### What exists
- **Confidence on every opinion**: `Opinion.confidence` (0-1), `probability`, `calibrated` flag and an evidence string
  (`brain/contracts.py:236-249`); the fallback sets confidence from the score's distance from 0.5
  (`fallbacks.py:155`).
- **"Signals are weak or disagree"** rule: WAIT when an uncalibrated opinion's confidence is below
  `uncertain_below = 0.3` (`m08_decide/policy.py:22-23`, `m08_decide/rules.py:58-62`).
- **Similar-case thresholds**: at least 30 similar cases before a hit rate is used (`policy.py:25`,
  `m08_decide/engine.py:75, 91`, `evidence.py:456-466`); M05 widens its key to find enough cases and records what was
  dropped (`contracts.py:200-212`).
- **Intervals reach a screen** in one place: the 5D lane panel shows "Could be as low as X or as high as Y" from a
  block-bootstrap 90% range, or "not measured" with the count of finished picks
  (`frontend/src/pages/HorizonPicks.tsx:107-115`, `api/v1/endpoints/lanes.py:218`). Score evidence shows "1 in N" with a past-results caveat
  (`score_evidence.py:270-310`). Customer card text only uses a % sign when the chance is calibrated
  (`frontend/src/trademind/beginner/cardText.ts:5, 23-26`).

### Partial
- `uncertain_below` looks at **one** opinion (the one `pick_opinion` selects, `brain/opinions.py:34-43`). It is the
  *size* of one score, not disagreement between opinions, so the wording "disagree" overstates it.
- Uncertainty reaches **decisions** only through that one rule and the similar-count rule; it never reduces size,
  and the allocator sizes on mode only (`allocator.py:183-185`).
- The % thresholds (0.3 and 30) are fixed numbers; I found no test that they match how often the signals are right
  **(not confirmed)**.

### Missing
- No interval or band on an individual idea card (only on the lane panel).
- No "how many models/opinions agree" count, no spread across M06 base models, no stored uncertainty per decision.
- No link from drift or reliability state (areas 3 and 5) into the card's confidence.

### Why it matters by horizon
- **5D**: the lane's bootstrap range is already honest about thin data. **10D**: not applicable now. **15D**: ideas lean on
  similar-case counts (30) and a single opinion; a card with 31 cases looks as sure as one with 3,000.

### Smallest next step
Store and show the **similar-case count and a "thin evidence" word** next to the hit rate on the idea card (the
fields `n_similar` and `widened` already exist in `Recall`). Presentation only. **Effort: 1 developer-day.**
Rename or split the "disagree" wording unless a true agreement test is added (area 2).

### Existing issues
None open specifically. Closest: #381 (holding guidance, open), #526.

---

## 5. Drift monitoring

### What exists
- **Feature drift (PSI)**: `brain/modules/m09_learn/drift.py` compares the active model's training window with recent
  `feature_snapshots` for the key features (`drift.py:44-53`, `psi` `:67`, bands at 0.1 and 0.25 `:97-99`, market-wide
  features collapsed to one row a day `:56-60`). It runs in the Saturday 10:00 IST learning job
  (`workers/scheduler.py:442-447`, `m09_learn/learn.py:159`) and is stored (`db/models/brain.py:128-139`).
- **Alarm**: PSI at or above 0.25 turns the weekly health line into a warning (`services/brain_weekly_health.py:45, 210-223`);
  it never touches a decision.
- **Score drift**: `prediction_reliability.psi_flag` (WATCH at 0.2) exists, needs a reference sample and at least `MIN_ROWS`
  scores (`prediction_reliability.py:70, 120-134, 294-320`).
- **Known skew**: the h05 lane rebuilds the old `obv_slope` formula so the lane scores match how models 2/16/17
  were trained, with a parity check (`brain/lanes/h05_features.py:5-7, 49`, `h05_parity.py`). Formula-change detection is #328
  (golden tests).
- **Freshness**: M01 flags stale bars per stock and market-wide (`m01_quality/quality.py:30, 43, 137-168`);
  the weekly check also watches side-feed age (`brain_weekly_health.py:40`).

### Partial
- The drift check covers **only the default model** (`drift_report(db)` with its default `model_name`,
  `drift.py:259`, called without a model at `learn.py:159`), so the 5D models 2, 16, 17 and the mid/small models are not checked.
- Score drift is **defined but not fed**: the weekly reliability job calls the report without a reference sample as far as
  I could see, so the line reads "drift: not measured" **(not confirmed; `drift=` is a parameter at
  `prediction_reliability.py:260` and only passed through at `:377`)**.
- The alarm is a **warning in a Saturday message**, not a same-day alert. Whether the Telegram message highlights it was not confirmed.
- **v1 scoring staleness (#353, open)**: the 15:40 ingest, 15:42 predict and 15:45 scan jobs have no "ingest finished"
  link, so a missing bar can be scored from the previous day's candle (issue text). That is v1 trading path and gated.
- The obv_slope skew is **known and worked around in the lane only**; prod serving of those models still
  differs (see `docs/model-audit/2026-11-24-score-trace-and-obv-slope.md`). No automatic check would catch a *new* skew
  until #328.

### Missing
- KS or distribution tests on **scores or outcomes over time** (only PSI exists); no **outcome drift** (hit rate sliding)
  schedule, which #526 asks for.
- No per-feature **train/serve parity check at serving time** (the lane has one; the live path does not).
- Drift state is not shown to the customer or the card.

### Why it matters by horizon
- **5D**: the models in the h05 lane are the ones with the stale-formula risk and no drift check, and the lane's verdict
  is still INCONCLUSIVE, so drift is the likeliest unexplained cause of a weak result. **10D**: none live.
  **15D**: the one model with drift coverage; the Saturday cadence suits a 15-day horizon but not a 5-day one.

### Smallest next step
Run the **existing** `drift_report` for every ACTIVE model (loop over `get_active_model` for each cap/horizon) and
pass the previous window's scores as the score-drift reference. Warning text only. **Effort: 1.5 developer-days**
(this is #526 scope items 2 and 3).

### Existing issues
**#526** (open): model drift alarm, coverage of all live models, scheduled outcome drift. Its item (1) threshold is already
in code (`brain_weekly_health.py:45, 210`), so the issue text is partly out of date. **#353** (stale candle, open),
**#246** (data freshness verification, open), #316 (closed), #464 (split-adjusted prices, open), #328 (golden tests).

---

## Summary table

| Area | Exists | Partial | Missing | Suggested next step | Effort (dev-days) | Existing issue |
|---|---|---|---|---|---|---|
| 1. Market regime | M10 judge, M03 facts, M04 caution-only, careful fallbacks, banner, DEFENSIVE sizing, recorded/derived mode history | One label for all horizons; no per-regime view of scores | Regime profile switching (parked); per-regime hit rates; "mode changed" event | Per-regime section in the reliability report using `market_mode_history` | 1.5-2 | #488, #672 (closed); none open |
| 2. Cross-horizon disagreement | Separate 5D/10D/15D workflows, guard #385, #341 fix, `horizon_records`, `horizon_ranks` | Horizons never mix and never compared; nightly writer off by default, 5D only | Any disagreement metric, stored or shown | Read-only 5D-vs-15D agreement query over stored records | 1-1.5 (needs a live second horizon) | #352, #260, #255 (none asks for it) |
| 3. Model reliability | Calibration table, honesty map, score evidence with identity check, scoreboards, h05 verdict, weekly report job | Labels only; evidence is 15D only; 5D evidence INCONCLUSIVE | One view by horizon, cap and regime; evidence freshness check | Add evidence-matches-model line to weekly health | 0.5 | #255, #616, #377 (closed) |
| 4. Uncertainty | Confidence field, weak-signal rule (0.3), 30-case threshold, lane 90% range, calibrated-only % | "Disagree" rule tests one opinion; uncertainty never changes size | Interval on idea cards; agreement count; link from drift/reliability | Show similar-case count and a "thin evidence" word on the card | 1 | none (closest #381, #526) |
| 5. Drift | Weekly PSI on features, 0.25 warning, score PSI function, M01 freshness, lane obv_slope parity | Default model only; score drift not fed; weekly not same-day; #353 open | KS or outcome drift; serve-time parity; customer-facing drift | Run drift for every active model plus score reference | 1.5 | #526, #353, #246, #464, #328 |

Items marked **(not confirmed)** should be checked by someone with the app running before they are used for a decision.
