# Model inputs by model: which inputs each saved model uses (#536, R03-T02)

Written 12 Dec 2026 (IST) against `main` `8f74c335`. Docs only: nothing was trained, activated or changed, and there was no production access.

## In one paragraph

Every model scores a stock from a fixed list of inputs (features) computed by `backend/src/swing_trade_ml/ml/features.py`. The list has grown over time,
and each saved model keeps the list it was trained with. So the three live 5-day models and the research models use different lists:

| Model | Inputs | Where the list comes from |
|---|---|---|
| Model 2 (`swing_classifier` v2, large caps, live) | **37** | `FEATURE_COLUMNS` at commit `abc9c0b` (4 Aug 2026) |
| Models 16 and 17 (`swing_classifier_midcap` v2, `swing_classifier_smallcap` v1, live) | **46** | `FEATURE_COLUMNS` at commit `7da460c` (6 Aug 2026): model 2's 37 plus 9 |
| 10-day and 15-day research models (never activated) | **53** | `FEATURE_COLUMNS` today |

Each list is an in-order subset of the next one, so the table below can show them side by side. A saved model scores with **its own** saved list
(`bundle["feature_names"]`, `strategies/ml_swing.py:117-119`), never with today's full list. The as-built audit
(`docs/model-audit/2026-11-24-as-built-models-2-16-17.md`, rows "Inputs" and "Input source") compared each saved artifact and its registry row with these
commits and found them identical in names and order.

**How this table was made:** the three lists were read straight from `FEATURE_COLUMNS` in `git show abc9c0b:backend/src/swing_trade_ml/ml/features.py`,
`git show 7da460c:...` and today's file, and compared in code. The group names follow the comments in today's file. To recheck it, run the same comparison;
the counts must stay 37, 46 and 53.

## Inputs

| # | Input | Group | Model 2 (37) | Models 16, 17 (46) | Research 10D / 15D (53) |
|---|---|---|---|---|---|
| 1 | `sma_10_ratio` | trend | yes | yes | yes |
| 2 | `sma_20_ratio` | trend | yes | yes | yes |
| 3 | `sma_50_ratio` | trend | yes | yes | yes |
| 4 | `sma_200_ratio` | trend | yes | yes | yes |
| 5 | `ema_12_ratio` | trend | yes | yes | yes |
| 6 | `ema_26_ratio` | trend | yes | yes | yes |
| 7 | `sma_10_50_cross` | trend | yes | yes | yes |
| 8 | `sma_50_200_cross` | trend | yes | yes | yes |
| 9 | `rsi_14` | momentum | yes | yes | yes |
| 10 | `macd` | momentum | yes | yes | yes |
| 11 | `macd_signal` | momentum | yes | yes | yes |
| 12 | `macd_hist` | momentum | yes | yes | yes |
| 13 | `stoch_k` | momentum | yes | yes | yes |
| 14 | `stoch_d` | momentum | yes | yes | yes |
| 15 | `williams_r` | momentum | yes | yes | yes |
| 16 | `roc_10` | momentum | yes | yes | yes |
| 17 | `roc_20` | momentum | yes | yes | yes |
| 18 | `atr_14_pct` | volatility | yes | yes | yes |
| 19 | `bb_position` | volatility | yes | yes | yes |
| 20 | `bb_width` | volatility | yes | yes | yes |
| 21 | `volatility_20` | volatility | yes | yes | yes |
| 22 | `volume_ratio_20` | volume | yes | yes | yes |
| 23 | `obv_slope` | volume | yes | yes | yes |
| 24 | `mfi_14` | volume | yes | yes | yes |
| 25 | `return_1d` | price structure | yes | yes | yes |
| 26 | `return_5d` | price structure | yes | yes | yes |
| 27 | `return_10d` | price structure | yes | yes | yes |
| 28 | `return_20d` | price structure | yes | yes | yes |
| 29 | `high_20_dist` | price structure | yes | yes | yes |
| 30 | `low_20_dist` | price structure | yes | yes | yes |
| 31 | `high_52w_dist` | price structure | yes | yes | yes |
| 32 | `gap_pct` | price structure | yes | yes | yes |
| 33 | `body_pct` | price structure | yes | yes | yes |
| 34 | `upper_wick_pct` | price structure | yes | yes | yes |
| 35 | `lower_wick_pct` | price structure | yes | yes | yes |
| 36 | `days_since_52w_high` | price structure | - | yes | yes |
| 37 | `days_since_52w_low` | price structure | - | yes | yes |
| 38 | `streak` | price structure | - | yes | yes |
| 39 | `adx_14` | regime | yes | yes | yes |
| 40 | `trend_strength` | regime | yes | yes | yes |
| 41 | `volatility_percentile_rank` | regime | - | yes | yes |
| 42 | `cmf_20` | volume | - | yes | yes |
| 43 | `relative_strength_5d` | market context (vs the index) | - | yes | yes |
| 44 | `relative_strength_20d` | market context (vs the index) | - | yes | yes |
| 45 | `nifty_volatility_20` | market context (vs the index) | - | yes | yes |
| 46 | `nifty_trend_regime` | market context (vs the index) | - | yes | yes |
| 47 | `sector_relative_strength_5d` | sector context | - | - | yes |
| 48 | `sector_relative_strength_20d` | sector context | - | - | yes |
| 49 | `sector_trend_regime` | sector context | - | - | yes |
| 50 | `vix_change_5d` | macro (India VIX) | - | - | yes |
| 51 | `vix_percentile_rank` | macro (India VIX) | - | - | yes |
| 52 | `breadth_pct_above_sma50` | market breadth | - | - | yes |
| 53 | `breadth_advance_pct` | market breadth | - | - | yes |

## What changed between the lists

- **Added for models 16 and 17 (9):** `days_since_52w_high`, `days_since_52w_low`, `streak`, `volatility_percentile_rank`, `cmf_20`, `relative_strength_5d`, `relative_strength_20d`, `nifty_volatility_20`, `nifty_trend_regime`.
- **Added later, research models only (7):** `sector_relative_strength_5d`, `sector_relative_strength_20d`, `sector_trend_regime`, `vix_change_5d`, `vix_percentile_rank`, `breadth_pct_above_sma50`, `breadth_advance_pct`.

## Known limits (not repeated in full here)

- `obv_slope` is served with a different formula from the one models 2, 16 and 17 were trained on (since 6 Oct 2026; `ml/features.py:296-300`, #272). Pinned by a strict xfail in
  `backend/tests/test_model_input_verification_272.py`.
- The formulas themselves are pinned by golden-output tests (`test_feature_golden.py`) and fingerprinted in model cards (`ml/model_card.py`). This page lists names only.
