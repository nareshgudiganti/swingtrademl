# Registry dead-path report (2026-12-04)

**What this is.** Every row in the model registry (`ml_models`) whose saved model file is no longer where the row says it is. Checked on the **local development database only** (Docker container `stml-postgres`, database `swing_trade_ml`). The production registry has NOT been checked: that needs the owner's approval and is listed as a follow-up below.

Why it matters: the registry still lists these models, but nothing can load them. No row was deleted, because `predictions.model_id` deletes with its model (`ON DELETE CASCADE`), so removing a row would destroy the stored predictions that point to it.

Made by `backend/scripts/registry_dead_paths.py` (read-only: it only reads, in a read-only database session).

## Result

- Registry rows: 278. Rows with a missing file: **216**. Rows with no path at all: 0.
- Rows whose missing file has a verified archived copy (same file name and same sha256 as the 2026-11-24 audit appendix): **0**.
- Rows whose file is lost (no verified archived copy): **216**.
- The 62 archived research files (see `2026-12-04-research-artifact-archive.md`) are all still present at their registry paths, so none of them appear here. The archive is a safety copy, not a replacement for a missing file.
- The earlier estimate of about 130 `wf_h15_*` rows was right (exactly 130); 86 rows of other families (grid tests, experiments, old `swing_classifier` versions) add to the total. Many are old walk-forward folds (versions v1, v3, v4, v5) whose files were replaced or cleaned up, plus rows that pointed into short-lived worktrees.

## Row counts before and after the note update

The only change made was to append one dated line to the existing `notes` text of each of these rows, on the local dev database, in a single transaction. Existing note text was kept.

| Table | Before | After |
|---|---|---|
| ml_models | 278 | 278 |
| predictions | 833 | 833 |

Rows that now carry the 2026-12-04 note: 216.

## Counts by family and version

| Family | Version | Class | Rows |
|---|---|---|---|
| exp_baseline_large | v1 | file lost | 1 |
| exp_h10 | v1 | file lost | 1 |
| exp_h20 | v1 | file lost | 1 |
| exp_h5 | v1 | file lost | 1 |
| exp_marketonly_large | v1 | file lost | 1 |
| exp_mid_all | v1 | file lost | 1 |
| exp_mid_baseline | v1 | file lost | 1 |
| exp_mid_sectoronly | v1 | file lost | 1 |
| exp_sectorfeat_large | v1 | file lost | 1 |
| exp_sectoronly_large | v1 | file lost | 1 |
| gridtest_h10 | v1 | file lost | 15 |
| gridtest_h15 | v1 | file lost | 15 |
| gridtest_h15 | v2 | file lost | 1 |
| gridtest_h5 | v1 | file lost | 15 |
| gridtest_h5 | v2 | file lost | 1 |
| real | v1 | file lost | 2 |
| swing_classifier | v1 | file lost | 1 |
| swing_classifier | v10 | file lost | 1 |
| swing_classifier | v11 | file lost | 1 |
| swing_classifier | v12 | file lost | 1 |
| swing_classifier | v2 | file lost | 1 |
| swing_classifier | v3 | file lost | 1 |
| swing_classifier | v4 | file lost | 1 |
| swing_classifier | v5 | file lost | 1 |
| swing_classifier | v6 | file lost | 1 |
| swing_classifier | v7 | file lost | 1 |
| swing_classifier | v8 | file lost | 1 |
| swing_classifier | v9 | file lost | 1 |
| swing_classifier_asof | v1 | file lost | 1 |
| swing_classifier_barrier | v1 | file lost | 1 |
| swing_classifier_barrier_cal | v1 | file lost | 1 |
| swing_classifier_barrier_cal_ev | v1 | file lost | 1 |
| swing_classifier_midcap | v1 | file lost | 1 |
| swing_classifier_midcap | v2 | file lost | 1 |
| swing_classifier_midcap | v3 | file lost | 1 |
| swing_classifier_midcap_barrier | v1 | file lost | 1 |
| swing_classifier_midcap_barrier_cal | v1 | file lost | 1 |
| swing_classifier_midcap_barrier_cal_ev | v1 | file lost | 1 |
| swing_classifier_smallcap | v1 | file lost | 1 |
| swing_classifier_smallcap | v2 | file lost | 1 |
| swing_classifier_smallcap_barrier | v1 | file lost | 1 |
| swing_classifier_smallcap_barrier_cal | v1 | file lost | 1 |
| swing_classifier_smallcap_barrier_cal_ev | v1 | file lost | 1 |
| wf_h15 | v1 | file lost | 58 |
| wf_h15 | v2 | file lost | 35 |
| wf_h15 | v3 | file lost | 13 |
| wf_h15 | v4 | file lost | 12 |
| wf_h15 | v5 | file lost | 12 |

## Follow-ups (not done)

- Check the production registry the same way. Needs the owner's approval (no production access was used here).
- Decide, with the owner, whether dead rows should be retired by a status change rather than a delete. A delete is not safe (it cascades to predictions).

## Appendix: every dead row

| id | Name | Version | Status | Class | Recorded path |
|---|---|---|---|---|---|
| 1 | swing_classifier | v1 | ARCHIVED | file lost | `/app/data/models/swing_classifier_v1.joblib` |
| 2 | swing_classifier | v2 | ACTIVE | file lost | `/app/data/models/swing_classifier_v2.joblib` |
| 3 | exp_h10t3 | v1 | TRAINED | file lost | `/app/data/models/exp_h10t3_v1.joblib` |
| 4 | exp_h20t5 | v1 | TRAINED | file lost | `/app/data/models/exp_h20t5_v1.joblib` |
| 5 | exp_h5t1 | v1 | TRAINED | file lost | `/app/data/models/exp_h5t1_v1.joblib` |
| 6 | swing_classifier | v3 | TRAINED | file lost | `/app/data/models/swing_classifier_v3.joblib` |
| 7 | swing_classifier | v4 | TRAINED | file lost | `/app/data/models/swing_classifier_v4.joblib` |
| 8 | swing_classifier | v5 | TRAINED | file lost | `/app/data/models/swing_classifier_v5.joblib` |
| 9 | swing_classifier | v6 | TRAINED | file lost | `/app/data/models/swing_classifier_v6.joblib` |
| 10 | swing_classifier | v7 | TRAINED | file lost | `/app/data/models/swing_classifier_v7.joblib` |
| 11 | swing_classifier | v8 | TRAINED | file lost | `/app/data/models/swing_classifier_v8.joblib` |
| 12 | swing_classifier | v9 | TRAINED | file lost | `/app/data/models/swing_classifier_v9.joblib` |
| 13 | swing_classifier | v10 | TRAINED | file lost | `/app/data/models/swing_classifier_v10.joblib` |
| 14 | swing_classifier | v11 | TRAINED | file lost | `/app/data/models/swing_classifier_v11.joblib` |
| 15 | swing_classifier_midcap | v1 | TRAINED | file lost | `/app/data/models/swing_classifier_midcap_v1.joblib` |
| 16 | swing_classifier_midcap | v2 | ACTIVE | file lost | `/app/data/models/swing_classifier_midcap_v2.joblib` |
| 17 | swing_classifier_smallcap | v1 | ACTIVE | file lost | `/app/data/models/swing_classifier_smallcap_v1.joblib` |
| 18 | swing_classifier | v12 | ARCHIVED | file lost | `/app/data/models/swing_classifier_v12.joblib` |
| 19 | swing_classifier_midcap | v3 | ARCHIVED | file lost | `/app/data/models/swing_classifier_midcap_v3.joblib` |
| 20 | swing_classifier_smallcap | v2 | ARCHIVED | file lost | `/app/data/models/swing_classifier_smallcap_v2.joblib` |
| 21 | exp_sectorfeat_large | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\exp_sectorfeat_large_v1.joblib` |
| 22 | exp_baseline_large | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\exp_baseline_large_v1.joblib` |
| 23 | exp_sectoronly_large | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\exp_sectoronly_large_v1.joblib` |
| 24 | exp_marketonly_large | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\exp_marketonly_large_v1.joblib` |
| 25 | exp_mid_baseline | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\exp_mid_baseline_v1.joblib` |
| 26 | exp_mid_sectoronly | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\exp_mid_sectoronly_v1.joblib` |
| 27 | exp_mid_all | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\exp_mid_all_v1.joblib` |
| 28 | swing_classifier_barrier | v1 | ACTIVE | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\swing_classifier_barrier_v1.joblib` |
| 29 | swing_classifier_midcap_barrier | v1 | ACTIVE | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\swing_classifier_midcap_barrier_v1.joblib` |
| 30 | swing_classifier_smallcap_barrier | v1 | ACTIVE | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\swing_classifier_smallcap_barrier_v1.joblib` |
| 31 | real15d_raw_20261008 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\agent-afd1c5e2137940111\backend\data\models\real15d_raw_20261008_v1.joblib` |
| 32 | real15d_cal_20261008 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\agent-afd1c5e2137940111\backend\data\models\real15d_cal_20261008_v1.joblib` |
| 33 | swing_classifier_barrier_cal | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\swing_classifier_barrier_cal_v1.joblib` |
| 34 | swing_classifier_midcap_barrier_cal | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\swing_classifier_midcap_barrier_cal_v1.joblib` |
| 35 | swing_classifier_smallcap_barrier_cal | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\swing_classifier_smallcap_barrier_cal_v1.joblib` |
| 36 | swing_classifier_midcap_barrier_cal_ev | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\agent-a7951c5d3dbd46270\data\models\swing_classifier_midcap_barrier_cal_ev_v1.joblib` |
| 37 | swing_classifier_barrier_cal_ev | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\agent-a7951c5d3dbd46270\data\models\swing_classifier_barrier_cal_ev_v1.joblib` |
| 38 | swing_classifier_smallcap_barrier_cal_ev | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\agent-a7951c5d3dbd46270\data\models\swing_classifier_smallcap_barrier_cal_ev_v1.joblib` |
| 39 | swing_classifier_asof_20260710 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\swing_classifier_asof_20260710_v1.joblib` |
| 40 | gridtest_h15_t8_s4_20260331 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h15_t8_s4_20260331_v1.joblib` |
| 41 | gridtest_h5_t2_s2_20260331 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h5_t2_s2_20260331_v1.joblib` |
| 42 | gridtest_h5_t2_s2_20241231 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h5_t2_s2_20241231_v1.joblib` |
| 43 | gridtest_h5_t3_s3_20241231 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h5_t3_s3_20241231_v1.joblib` |
| 44 | gridtest_h5_t5_s3_20241231 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h5_t5_s3_20241231_v1.joblib` |
| 45 | gridtest_h5_t5_s4_20241231 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h5_t5_s4_20241231_v1.joblib` |
| 46 | gridtest_h5_t8_s4_20241231 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h5_t8_s4_20241231_v1.joblib` |
| 47 | gridtest_h10_t2_s2_20241231 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h10_t2_s2_20241231_v1.joblib` |
| 48 | gridtest_h10_t3_s3_20241231 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h10_t3_s3_20241231_v1.joblib` |
| 49 | gridtest_h10_t5_s3_20241231 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h10_t5_s3_20241231_v1.joblib` |
| 50 | gridtest_h10_t5_s4_20241231 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h10_t5_s4_20241231_v1.joblib` |
| 51 | gridtest_h10_t8_s4_20241231 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h10_t8_s4_20241231_v1.joblib` |
| 52 | gridtest_h15_t2_s2_20241231 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h15_t2_s2_20241231_v1.joblib` |
| 53 | gridtest_h15_t3_s3_20241231 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h15_t3_s3_20241231_v1.joblib` |
| 54 | gridtest_h15_t5_s3_20241231 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h15_t5_s3_20241231_v1.joblib` |
| 55 | gridtest_h15_t5_s4_20241231 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h15_t5_s4_20241231_v1.joblib` |
| 56 | gridtest_h15_t8_s4_20241231 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h15_t8_s4_20241231_v1.joblib` |
| 57 | gridtest_h5_t2_s2_20250630 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h5_t2_s2_20250630_v1.joblib` |
| 58 | gridtest_h5_t3_s3_20250630 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h5_t3_s3_20250630_v1.joblib` |
| 59 | gridtest_h5_t5_s3_20250630 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h5_t5_s3_20250630_v1.joblib` |
| 60 | gridtest_h5_t5_s4_20250630 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h5_t5_s4_20250630_v1.joblib` |
| 61 | gridtest_h5_t8_s4_20250630 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h5_t8_s4_20250630_v1.joblib` |
| 62 | gridtest_h10_t2_s2_20250630 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h10_t2_s2_20250630_v1.joblib` |
| 63 | gridtest_h10_t3_s3_20250630 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h10_t3_s3_20250630_v1.joblib` |
| 64 | gridtest_h10_t5_s3_20250630 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h10_t5_s3_20250630_v1.joblib` |
| 65 | gridtest_h10_t5_s4_20250630 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h10_t5_s4_20250630_v1.joblib` |
| 66 | gridtest_h10_t8_s4_20250630 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h10_t8_s4_20250630_v1.joblib` |
| 67 | gridtest_h15_t2_s2_20250630 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h15_t2_s2_20250630_v1.joblib` |
| 68 | gridtest_h15_t3_s3_20250630 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h15_t3_s3_20250630_v1.joblib` |
| 69 | gridtest_h15_t5_s3_20250630 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h15_t5_s3_20250630_v1.joblib` |
| 70 | gridtest_h15_t5_s4_20250630 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h15_t5_s4_20250630_v1.joblib` |
| 71 | gridtest_h15_t8_s4_20250630 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h15_t8_s4_20250630_v1.joblib` |
| 72 | gridtest_h5_t2_s2_20260331 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h5_t2_s2_20260331_v2.joblib` |
| 73 | gridtest_h5_t3_s3_20260331 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h5_t3_s3_20260331_v1.joblib` |
| 74 | wf_h15_20250930 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20250930_v1.joblib` |
| 75 | gridtest_h5_t5_s3_20260331 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h5_t5_s3_20260331_v1.joblib` |
| 76 | wf_h15_20251028 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20251028_v1.joblib` |
| 77 | wf_h15_20251125 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20251125_v1.joblib` |
| 78 | gridtest_h5_t5_s4_20260331 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h5_t5_s4_20260331_v1.joblib` |
| 79 | wf_h15_20251223 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20251223_v1.joblib` |
| 80 | gridtest_h5_t8_s4_20260331 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h5_t8_s4_20260331_v1.joblib` |
| 81 | wf_h15_20260120 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260120_v1.joblib` |
| 82 | gridtest_h10_t2_s2_20260331 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h10_t2_s2_20260331_v1.joblib` |
| 83 | wf_h15_20260217 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260217_v1.joblib` |
| 84 | gridtest_h10_t3_s3_20260331 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h10_t3_s3_20260331_v1.joblib` |
| 85 | wf_h15_20260317 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260317_v1.joblib` |
| 86 | gridtest_h10_t5_s3_20260331 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h10_t5_s3_20260331_v1.joblib` |
| 87 | wf_h15_20260414 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260414_v1.joblib` |
| 88 | gridtest_h10_t5_s4_20260331 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h10_t5_s4_20260331_v1.joblib` |
| 89 | wf_h15_20260512 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260512_v1.joblib` |
| 90 | gridtest_h10_t8_s4_20260331 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h10_t8_s4_20260331_v1.joblib` |
| 91 | wf_h15_20260609 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260609_v1.joblib` |
| 92 | gridtest_h15_t2_s2_20260331 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h15_t2_s2_20260331_v1.joblib` |
| 93 | wf_h15_20260707 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260707_v1.joblib` |
| 94 | gridtest_h15_t3_s3_20260331 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h15_t3_s3_20260331_v1.joblib` |
| 95 | wf_h15_20260804 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260804_v1.joblib` |
| 96 | gridtest_h15_t5_s3_20260331 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h15_t5_s3_20260331_v1.joblib` |
| 97 | gridtest_h15_t5_s4_20260331 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h15_t5_s4_20260331_v1.joblib` |
| 98 | gridtest_h15_t8_s4_20260331 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\gridtest_h15_t8_s4_20260331_v2.joblib` |
| 99 | wf_h15_20250930 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20250930_v2.joblib` |
| 100 | wf_h15_20251028 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20251028_v2.joblib` |
| 101 | wf_h15_20251125 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20251125_v2.joblib` |
| 102 | wf_h15_20251223 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20251223_v2.joblib` |
| 103 | wf_h15_20260120 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260120_v2.joblib` |
| 104 | wf_h15_20260217 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260217_v2.joblib` |
| 105 | wf_h15_20260317 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260317_v2.joblib` |
| 106 | wf_h15_20260414 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260414_v2.joblib` |
| 107 | wf_h15_20260512 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260512_v2.joblib` |
| 108 | wf_h15_20260609 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260609_v2.joblib` |
| 109 | wf_h15_20260707 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260707_v2.joblib` |
| 110 | wf_h15_20260804 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260804_v2.joblib` |
| 111 | wf_h15_20230630 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20230630_v1.joblib` |
| 112 | wf_h15_20230728 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20230728_v1.joblib` |
| 113 | wf_h15_20230825 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20230825_v1.joblib` |
| 114 | wf_h15_20230922 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20230922_v1.joblib` |
| 115 | wf_h15_20231020 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20231020_v1.joblib` |
| 116 | wf_h15_20231117 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20231117_v1.joblib` |
| 117 | wf_h15_20231215 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20231215_v1.joblib` |
| 118 | wf_h15_20240112 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20240112_v1.joblib` |
| 119 | wf_h15_20240209 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20240209_v1.joblib` |
| 120 | wf_h15_20240308 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20240308_v1.joblib` |
| 121 | wf_h15_20240405 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20240405_v1.joblib` |
| 122 | wf_h15_20240503 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20240503_v1.joblib` |
| 123 | wf_h15_20240531 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20240531_v1.joblib` |
| 124 | wf_h15_20240628 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20240628_v1.joblib` |
| 125 | wf_h15_20240726 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20240726_v1.joblib` |
| 126 | wf_h15_20250930 | v3 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20250930_v3.joblib` |
| 127 | wf_h15_20240823 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20240823_v1.joblib` |
| 128 | wf_h15_20251028 | v3 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20251028_v3.joblib` |
| 129 | wf_h15_20240920 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20240920_v1.joblib` |
| 130 | wf_h15_20251125 | v3 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20251125_v3.joblib` |
| 131 | wf_h15_20241018 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20241018_v1.joblib` |
| 132 | wf_h15_20251223 | v3 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20251223_v3.joblib` |
| 133 | wf_h15_20241115 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20241115_v1.joblib` |
| 134 | wf_h15_20260120 | v3 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260120_v3.joblib` |
| 135 | wf_h15_20241213 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20241213_v1.joblib` |
| 136 | wf_h15_20260217 | v3 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260217_v3.joblib` |
| 137 | wf_h15_20250110 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20250110_v1.joblib` |
| 138 | wf_h15_20260317 | v3 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260317_v3.joblib` |
| 139 | wf_h15_20260414 | v3 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260414_v3.joblib` |
| 140 | wf_h15_20260512 | v3 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260512_v3.joblib` |
| 141 | wf_h15_20250930 | v4 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20250930_v4.joblib` |
| 142 | wf_h15_20260609 | v3 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260609_v3.joblib` |
| 143 | wf_h15_20251028 | v4 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20251028_v4.joblib` |
| 144 | wf_h15_20260707 | v3 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260707_v3.joblib` |
| 145 | wf_h15_20251125 | v4 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20251125_v4.joblib` |
| 146 | wf_h15_20260804 | v3 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260804_v3.joblib` |
| 147 | wf_h15_20251223 | v4 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20251223_v4.joblib` |
| 148 | wf_h15_20260901 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260901_v1.joblib` |
| 149 | wf_h15_20260120 | v4 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260120_v4.joblib` |
| 150 | wf_h15_20260217 | v4 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260217_v4.joblib` |
| 151 | wf_h15_20260317 | v4 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260317_v4.joblib` |
| 152 | wf_h15_20260414 | v4 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260414_v4.joblib` |
| 153 | wf_h15_20260512 | v4 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260512_v4.joblib` |
| 154 | wf_h15_20260609 | v4 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260609_v4.joblib` |
| 155 | wf_h15_20260707 | v4 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260707_v4.joblib` |
| 156 | wf_h15_20260804 | v4 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260804_v4.joblib` |
| 157 | wf_h15_20260901 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260901_v2.joblib` |
| 158 | wf_h15_20250930 | v5 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20250930_v5.joblib` |
| 159 | wf_h15_20251028 | v5 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20251028_v5.joblib` |
| 160 | wf_h15_20251125 | v5 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20251125_v5.joblib` |
| 161 | wf_h15_20251223 | v5 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20251223_v5.joblib` |
| 162 | wf_h15_20260120 | v5 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260120_v5.joblib` |
| 163 | wf_h15_20260217 | v5 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260217_v5.joblib` |
| 164 | wf_h15_20260317 | v5 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260317_v5.joblib` |
| 165 | wf_h15_20260414 | v5 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260414_v5.joblib` |
| 166 | wf_h15_20260512 | v5 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260512_v5.joblib` |
| 167 | wf_h15_20260609 | v5 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260609_v5.joblib` |
| 168 | wf_h15_20260707 | v5 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260707_v5.joblib` |
| 169 | wf_h15_20260804 | v5 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260804_v5.joblib` |
| 170 | wf_h15_20260901 | v3 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260901_v3.joblib` |
| 171 | wf_h15_20250131 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20250131_v1.joblib` |
| 172 | wf_h15_20250228 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20250228_v1.joblib` |
| 173 | wf_h15_20250328 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20250328_v1.joblib` |
| 174 | wf_h15_20250425 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20250425_v1.joblib` |
| 175 | wf_h15_20250523 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20250523_v1.joblib` |
| 176 | wf_h15_20250620 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20250620_v1.joblib` |
| 177 | wf_h15_20250718 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20250718_v1.joblib` |
| 178 | wf_h15_20250815 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20250815_v1.joblib` |
| 179 | wf_h15_20250912 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20250912_v1.joblib` |
| 180 | wf_h15_20251010 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20251010_v1.joblib` |
| 181 | wf_h15_20251107 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20251107_v1.joblib` |
| 182 | wf_h15_20251205 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20251205_v1.joblib` |
| 183 | wf_h15_20260102 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260102_v1.joblib` |
| 184 | wf_h15_20260130 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260130_v1.joblib` |
| 185 | wf_h15_20260227 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260227_v1.joblib` |
| 186 | wf_h15_20260327 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260327_v1.joblib` |
| 187 | wf_h15_20260424 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260424_v1.joblib` |
| 188 | wf_h15_20260522 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260522_v1.joblib` |
| 189 | wf_h15_20260619 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260619_v1.joblib` |
| 190 | wf_h15_20260717 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\backend\data\models\wf_h15_20260717_v1.joblib` |
| 191 | wf_h15_20230630 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\ps-wave2\backend\data\models\wf_h15_20230630_v2.joblib` |
| 192 | wf_h15_20230728 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\ps-wave2\backend\data\models\wf_h15_20230728_v2.joblib` |
| 193 | wf_h15_20230825 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\ps-wave2\backend\data\models\wf_h15_20230825_v2.joblib` |
| 194 | wf_h15_20230922 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\ps-wave2\backend\data\models\wf_h15_20230922_v2.joblib` |
| 195 | wf_h15_20231020 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\ps-wave2\backend\data\models\wf_h15_20231020_v2.joblib` |
| 196 | wf_h15_20231117 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\ps-wave2\backend\data\models\wf_h15_20231117_v2.joblib` |
| 197 | wf_h15_20231215 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\ps-wave2\backend\data\models\wf_h15_20231215_v2.joblib` |
| 198 | wf_h15_20240112 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\ps-wave2\backend\data\models\wf_h15_20240112_v2.joblib` |
| 199 | wf_h15_20240209 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\ps-wave2\backend\data\models\wf_h15_20240209_v2.joblib` |
| 200 | wf_h15_20240308 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\ps-wave2\backend\data\models\wf_h15_20240308_v2.joblib` |
| 201 | wf_h15_20240405 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\ps-wave2\backend\data\models\wf_h15_20240405_v2.joblib` |
| 202 | wf_h15_20240503 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\ps-wave2\backend\data\models\wf_h15_20240503_v2.joblib` |
| 203 | wf_h15_20240531 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\ps-wave2\backend\data\models\wf_h15_20240531_v2.joblib` |
| 204 | wf_h15_20240628 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\ps-wave2\backend\data\models\wf_h15_20240628_v2.joblib` |
| 205 | wf_h15_20240726 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\ps-wave2\backend\data\models\wf_h15_20240726_v2.joblib` |
| 206 | wf_h15_20240823 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\ps-wave2\backend\data\models\wf_h15_20240823_v2.joblib` |
| 207 | wf_h15_20240920 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\ps-wave2\backend\data\models\wf_h15_20240920_v2.joblib` |
| 208 | wf_h15_20241018 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\ps-wave2\backend\data\models\wf_h15_20241018_v2.joblib` |
| 209 | wf_h15_20241115 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\ps-wave2\backend\data\models\wf_h15_20241115_v2.joblib` |
| 210 | wf_h15_20241213 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\ps-wave2\backend\data\models\wf_h15_20241213_v2.joblib` |
| 211 | wf_h15_20250110 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\ps-wave2\backend\data\models\wf_h15_20250110_v2.joblib` |
| 212 | wf_h15_20260129 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\ps-wave2\backend\data\models\wf_h15_20260129_v1.joblib` |
| 213 | wf_h15_20240828 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\ps-wave2\backend\data\models\wf_h15_20240828_v1.joblib` |
| 214 | wf_h15_20241112 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\ps-wave2\backend\data\models\wf_h15_20241112_v1.joblib` |
| 215 | wf_h15_20250107 | v1 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\ps-wave2\backend\data\models\wf_h15_20250107_v1.joblib` |
| 216 | wf_h15_20240828 | v2 | TRAINED | file lost | `D:\machine learning\swing-trade-bot\.claude\worktrees\ps-wave2\backend\data\models\wf_h15_20240828_v2.joblib` |
