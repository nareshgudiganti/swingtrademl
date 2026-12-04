# #274 Final results for the frozen models 2, 16 and 17: plan and steps

Date: 2026-12-03 (IST). Branch `report/274-frozen-model-results`. Status: PLAN ONLY. No production data was read to write this.

## 1. Plain-English summary

- The real forward evidence for the three frozen 5-day models (2 = large caps, 16 = mid caps, 17 = small caps) was collected by the **h05 lane on production**. It is stored in four database tables (below). This computer has **none of it**: the local copies of the database hold zero h05 rows.
- So **a real final report cannot be produced locally.** It can be produced only from production, by the owner (or the lead with the owner's approval), using two read-only owner-only web addresses that already exist. Nothing needs to be deployed or changed on production.
- Everything needed to turn those two answers into a readable page is now in the repo: a small pure script, `shadow_lanes/final_results.py`, that reads the two saved files and prints one page. It recalculates nothing and invents nothing.
- The page compares the models' top-5 picks against: every eligible stock, random five picks (same days, same costs) and the NIFTY 50 index over each trade's own days, all after the lane's assumed costs. It keeps completed, immature, missing and blocked cases apart and shows the number of cases beside every figure.
- **Gap:** the lane's forward data has **no momentum baseline**. Momentum exists only in the research harness (`brain/lanes/r4_5d.py`, a backtest-style comparison). A forward momentum comparison would need new scoring code, which this task does not add. Decision needed (section 7).

## 2. Where the data lives

| What | Where | Notes |
|---|---|---|
| One row per stock per signal day (score, rank, selected, label and shadow-trade outcome, net return, flags) | table `h05_signals` | append-only (database triggers) |
| One row per run, group and day (universe size, scored, shortfall) | `h05_group_days` | |
| Runs (window, protocol hash, frozen model identities) | `h05_runs` | up to 3 runs of 60 signal sessions |
| Missed sessions and lane stops, with the stored reason | `h05_events` | never made up later |
| NIFTY 50 candles (index comparison) | candle table read by `shadow_lanes/horizon_report.nifty_bars` | |
| Older, separate record: v1 predictions of models 2/16/17 with their result | table `predictions` (`label_kind = 'endpoint'`, `actual_return`, `was_correct`) | the v1 bot's own scoring, not the h05 protocol; see section 6 |

Jobs: the daily h05 job (`brain/lanes/h05_job.py`, command `h05_cli daily`) records the latest session, reports misses and matures outcomes. Environment: production. The date range and the number of matured 5-session results are **unknown to me** (no production access); the report below states them (`days_recorded`, `sessions_in_window`, `scored`, `pending_outcomes`).

What was checked locally, read-only (counts only, test credentials from committed source, read-only sessions): `h05_runs`, `h05_signals`, `h05_group_days` and `h05_events` are empty in `swing_trade_ml`, `swing_trade_ml_view`, `swing_trade_ml_f2real`, `swing_trade_ml_groww`, `swing_demo` and `swing_trade_ml_test`; absent in two others. The `.env` file was not read and the local web stack (which needs the API key) was not called.

## 3. What the report computes (all existing code, not changed)

- The h05 report (`brain/lanes/h05_report.py`, `GET /api/v1/research/h05/report`), per run and per cap group, never pooled across groups:
  - cases: signal days, stock-days scored, not scored (with reasons), counted picks, repeats not counted, immature outcomes, missed sessions with reasons;
  - endpoint question: did the close 5 sessions later reach +2% over the signal close; picks vs every eligible stock;
  - shadow trade (+2% target, -4% stop, at most 5 sessions, entry at the next open, frozen costs and slippage): picks vs every eligible stock vs the random-five 5th to 95th percentile range, plus the higher-cost test;
  - a 90% block-bootstrap range (blocks of 5 signal days) for the daily edge over every eligible stock and for the picks' own daily net return;
  - the frozen verdict (SELECTION and ECONOMIC, per group, per run, then the 3-run combined rule) only if the protocol hash was accepted and the run is closed with every outcome matured; otherwise "waiting".
- The outcome ledger (`shadow_lanes/outcome_ledger.py`, `GET /api/v1/research/lanes/outcome-ledger`): one row per recorded pick with status completed, immature, missing or blocked, gross and net return, NIFTY return over the trade window, and excess over NIFTY; one row per missed session; totals that must reconcile.
- The new `final_results.py` only joins the two: copies the report's figures, counts ledger statuses per run and group, averages the ledger's stored returns against NIFTY and prints whether all totals reconcile. It adds **no** uncertainty range of its own (overlapping trades would make a naive one misleading); the ranges are the report's.

## 4. Exact read-only steps for production numbers (need the owner's approval first)

These are production reads, so they need the owner's explicit approval. Nothing below writes, deploys or starts a run. Both addresses are GET only and owner only.

1. Owner (signed in as the owner) opens, or the lead calls with the owner's approval and the owner key in a header, never written to a file or printed:
   - `GET https://swingtrademl.com/api/v1/research/h05/protocol` (accepted? hash? is the lane enabled?)
   - `GET https://swingtrademl.com/api/v1/research/h05/report` and save the answer as `report.json`
   - `GET https://swingtrademl.com/api/v1/research/lanes/outcome-ledger` and save the answer as `ledger.json`
2. Render the page on any machine with the repo (no database needed):
   `python -m swing_trade_ml.shadow_lanes.final_results --report report.json --ledger ledger.json --out final.md`
   (use `backend/.venv/Scripts/python.exe`, run from `backend/`).
3. Check before quoting anything: the protocol answer says `accepted: true` (otherwise the page shows measurements and no verdict, as designed); every run is `closed`; `pending_outcomes` is 0 for each group; "every total reconciles" is True; the models' identities in `runs[].models` are the frozen ones.
4. Optional second source, owner-run SQL on production, read-only (the v1 record of the same models, separate from h05):
   `select model_id, count(*), min(ts), max(ts), count(actual_return), avg(was_correct::int) from predictions where model_id in (2,16,17) and label_kind = 'endpoint' group by model_id;`
   Report it as the v1 bot's own scoring, never mixed with the h05 numbers.

## 5. Known caveats (issue #342 and others)

1. The cost text in the protocol says the depository charge is "about 15.9 bps" and round trips of 58/78/88 bps. Correct values are about 1.6 bps and about 44/64/74 bps. The **code charges correctly** (Rs 15.93 per sell), so results are not affected. Show the correct figures; do not edit the hashed protocol.
2. A matured day counts when at least 10 stocks were **scored** that day (the text says "eligible"). Quote it as scored.
3. The random-five comparison figure may differ between runs of the report if the database returns rows in a different order (no ORDER BY). It does not affect the SELECTION or ECONOMIC verdict. Treat its range as approximate; do not quote it to more than the stated percentile range.
4. Slippage (10/20/25 bps per side for large/mid/small) is an assumption from daily candles, not measured fills. The higher-cost test is the check on it.
5. The h05 lane can grade a session from a provisional midday candle (pinned lane code, tracked with #353). Flagged rows (`trade_flags`) are shown unchanged in the ledger.
6. Prices are unadjusted; an overnight move over 20% in a trade window is flagged and reported with and without.
7. Results are hypothetical fixed-rule selections, not executable portfolio returns; a score is a ranking number, not a probability.
8. Three positive runs would not by themselves prove an edge (the report says so while no verdict is calculated).

## 6. Local numbers

None for the trial. The local database (`swing_trade_ml`) is an old copy: its v1 `predictions` for models 2/16/17 cover 2026-08 to 2026-09 only (model 2: 637 rows, 588 scored; 16: 98; 17: 49) and its brain runs stop on 2026-10-16. That is **before the trial, from a different scoring process, and is NOT production evidence**. I did not compute or quote any performance figure from it.

## 7. Open questions for the owner

1. Approve the three production GET reads in section 4? (No change, no deploy.)
2. Is a momentum comparison required for the final report? The lane does not record one. Options: (a) accept every-stock, random-five and NIFTY as the baselines; (b) approve a separate research step that computes momentum five on the same signal days from stored candles (new code, clearly labelled research, outside the signed protocol).
3. Was the protocol hash accepted on production and are the runs closed? If not, the report is measurements only and no verdict is allowed.
