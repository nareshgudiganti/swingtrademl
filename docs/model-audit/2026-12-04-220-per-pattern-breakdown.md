# #220 step B1: per-pattern breakdown of the existing 5-day large-cap candidates

Run 2026-12-04 (IST), read-only, no research slot used. Figures: `2026-12-04-220-per-pattern-breakdown.json`; script:
`backend/scripts/research/r220_per_pattern.py`. **Every figure is selection-biased exploratory evidence** (the fixed 52 large
caps, survivors by construction) on **one local snapshot** (newest session 2026-09-07 IST, snapshot sha256 `d95091a1...`, identical to #219).
Nothing was trained as a new candidate, registered, activated, promoted or written to any database.

## Plain-English answer

**No. There is no pattern where the shared scorer shows an edge with enough samples to justify a pattern-specific model.
Recommendation (a): keep one shared scorer and close #220.**

* The codebase has four scan patterns (pullback in an up-trend, breakout, tight base, breakdown). They are not stored anywhere for past days; they are
  recomputed from candles by the Brain's own rule file. Three of the four are rare: breakout, breakdown and base cover 2.7%, 1.8% and 0.4% of
  stock-days. On most days fewer than 5 of the 52 stocks carry them, so no pick-vs-average comparison is possible. Only "pullback in an up-trend" (20% to 22% of stock-days)
  has enough volume to measure, and "any pattern" as a whole.
* On pullback and on "any pattern", all three candidates (model 2, LightGBM, logistic) are indistinguishable from the average stock of the same pattern,
  or worse. In the primary window every edge range includes zero. In the long window C2 on pullback is significantly **worse** than the average pullback stock (-0.23% [-0.45, -0.01]).
* Picks lose money after costs in nearly every pattern group (about -0.4% to -0.8% per trade), as the average stock does under this rule (#219).
* The patterns themselves do not carry an edge either: the average pullback stock beats the whole pool by only +0.03% to +0.08% per trade, ranges include zero.
* Only one number looks good: C2 picks that were also "breakdown" in the long window, +1.2% edge on **18 picks over 15 days**. That is far below any usable sample, the
  same picks under C3 show -0.57%, and it is one of many looks. It is not evidence.
* Even if a pattern did show an edge, a pattern-specific model would not have the data: before the primary window only 124 (base), 596 (breakdown) and 1,218 (breakout)
  labelled training rows exist (pullback has 8,992). The whole 52-stock history has 38,873 rows.

## What "pattern" means in this codebase (step 1)

* **Definition:** `backend/src/swing_trade_ml/brain/modules/m12_stock/setups.py:47-89` `find_setups(bars)`: four labels, exact rules, pure, point-in-time
  (bars must end at the run date, at least 60 bars). Pullback in up-trend (20-day average above 50-day, 50-day rising over 10 days, low touches the 20-day
  average within 1%, close not more than 2% below it), breakout (close above the prior 20-day high on at least 1.5x volume), base (last 10 days' range under 1.5x ATR14),
  breakdown (close below the prior 20-day low on at least 1.5x volume; the only one that argues against buying).
* **Used by:** M12 stock brain (`m12_stock/module.py:35-44`, all four weights are 0.0, SHADOW mode; its docstring records that none beat a random day on 5 years of
  15-day watchlist data); the saved-screens pattern filter (`services/saved_screens.py:27` `PATTERNS`, `services/screen_digest.py:154-166` `_setups`, recomputed
  from `DatedReader(...).ohlcv(symbol, 300)` as of the run).
* **Stored tag?** No. Brain ideas store `signals = [s.label ...]` only inside brain runs (`module.py:95`), live prod runs since 2026-10 only; there is no pattern field
  on stock-days, signals or a table for history. So for history the patterns were **recomputed point-in-time** with this same function (last 300 bars up to and
  including the signal session, as `_setups` does). No new pattern was invented. v1 strategies (`strategies/sma_crossover.py`) have crossover signals, not scan patterns.
* The local dev DB lacks a column the newest ORM expects (`instruments.security_id`), so the run used the #219 code tree (which matches this DB) for loading; `setups.py` is
  byte-identical there and on origin/main (same git blob `21267f41`).

## Method (same as #219, nothing tuned)

Same 52 large caps, calendar, costs (~44 bps), reference trade rule (+2% / -4% / 5 sessions, `h05_rules.simulate_trade`), purged walk-forward, repeat rule, 90% block
bootstrap (blocks of 5 days, 2,000 draws, seed 7), windows W_M2 (primary: 3 runs, 180 signal days, signals 2025-10-28 to 2026-07-21) and W_FULL (secondary: 11 runs, 660 days).
C1 = model 2 as served (W_M2 only; in-sample in W_FULL, not used there). C2/C3 = the same walk-forward fits #219 makes, re-run **for scoring only** (no change to config, data or
features; library versions identical). **Reproduction check:** the unfiltered top-5 means and ranges match #219 (W_M2 picks' net C1 -0.475, C2 -0.619, C3 -0.700; W_FULL C2 -0.489, C3 -0.568;
edges C1 0.00, C2 -0.144, C3 -0.216). The #219 code files themselves differ from their pre-registered hashes (post-review commits on the #219 branch); data snapshot, feature set, configs, universe and rule hashes all match.

Two ways of using one shared scorer with patterns:
* **A, tag:** the scorer's normal top 5 (all stocks); keep the picks that carry the pattern; compare with every stock carrying the pattern that day (day counts if at least 5 tagged stocks).
* **B, filter:** top 5 by the same score among only stocks carrying the pattern (own pool, #219's rule of at least 10 scored stocks).

**Sample threshold (stated, not tuned to results):** a pattern-architecture cell is "evaluable" only with at least **100 matured days and 300 counted picks**. Reason: with the #219 pooled
range half-widths (about 0.25% to 0.35% per trade at ~170 to 640 days) a sample below this gives ranges too wide to rule out a plus or minus 0.5% edge; below ~10 days a block of 5 days is not even defined.
For a pattern-specific model I additionally require at least 5,000 labelled training rows (model 2 trained on about 15k to 46k).

## Coverage (stock-days among the 52, W_FULL / W_M2)

| Group | Share of stock-days | Days with at least 5 tagged stocks (of 660 / 180) | Days with at least 10 | Labelled training rows before W_M2 |
|---|---|---|---|---|
| Pullback in up-trend | 22.3% / 20.0% (7,512 / 1,836) | 574 / 150 | 390 / 100 | 8,992 |
| Breakout | 2.7% / 2.4% (901 / 219) | 37 / 5 | 4 / 0 | 1,218 |
| Base | 0.4% / 0.4% (133 / 37) | 0 / 0 | 0 / 0 | 124 |
| Breakdown | 1.8% / 2.2% (607 / 205) | 28 / 13 | 5 / 2 | 596 |
| Any pattern | 26.9% / 24.8% (9,044 / 2,273) | 618 / 163 | 467 / 122 | 10,782 |
| No pattern | 73.1% / 75.2% | 660 / 180 | 660 / 180 | 28,091 |

Average after-cost net per trade of every stock carrying the pattern (W_FULL): pullback -0.42%, breakout -0.70%, base -0.47%, breakdown -0.30%, any -0.44%, none -0.49%.

## Results, primary window W_M2 (percent per trade after costs, 90% range in brackets)

Edge = picks minus the average stock carrying the same pattern that day. "ev" = meets the sample threshold; "low" = too few samples, shown for completeness only.

| Cand. | Group | Arch. | Days | Picks | Picks' net | Edge | Sample |
|---|---|---|---|---|---|---|---|
| C1 | Pullback | A | 56 | 78 | -0.41 [-1.12, +0.02] | +0.00 [-0.55, +0.27] | low |
| C1 | Pullback | B | 97 | 323 | -0.34 [-0.72, -0.02] | +0.20 [-0.10, +0.41] | low (days) |
| C1 | Any | A | 71 | 98 | -0.43 [-0.93, -0.12] | +0.01 [-0.44, +0.25] | low |
| C1 | Any | B | 117 | 396 | -0.41 [-0.78, -0.11] | +0.13 [-0.15, +0.34] | ev |
| C1 | None | B | 174 | 409 | -0.52 [-0.81, -0.16] | -0.04 [-0.25, +0.21] | ev |
| C2 | Pullback | A | 66 | 94 | -0.79 [-1.17, -0.17] | -0.34 [-0.72, +0.18] | low |
| C2 | Pullback | B | 93 | 335 | -0.57 [-0.90, -0.27] | -0.05 [-0.32, +0.16] | low (days) |
| C2 | Any | B | 117 | 413 | -0.48 [-0.80, -0.15] | +0.07 [-0.18, +0.29] | ev |
| C3 | Pullback | A | 49 | 60 | -0.36 [-0.84, +0.17] | +0.16 [-0.33, +0.59] | low |
| C3 | Pullback | B | 93 | 318 | -0.55 [-0.90, -0.19] | -0.06 [-0.32, +0.21] | low (days) |
| C3 | Any | B | 114 | 406 | -0.59 [-0.90, -0.20] | -0.06 [-0.26, +0.20] | ev |

Breakout, base and breakdown: 0 to 8 days and 0 to 12 picks in A, and 0 to 2 days in B. No range can be computed; all "low". Full table for every cell: the JSON.
Label AUC of each score inside the pattern: pullback 0.535 / 0.484 / 0.554 (C1/C2/C3), any pattern 0.529 / 0.508 / 0.544; none 0.530 / 0.572 / 0.521: nothing stands apart from the no-pattern stocks.

## Results, secondary window W_FULL (C2, C3 only; C1 is in-sample there)

| Cand. | Group | Arch. | Days | Picks | Picks' net | Edge | Sample |
|---|---|---|---|---|---|---|---|
| C2 | Pullback | A | 259 | 366 | -0.76 [-1.02, -0.49] | **-0.23 [-0.45, -0.01]** | ev |
| C2 | Pullback | B | 370 | 1,233 | -0.40 [-0.60, -0.22] | -0.03 [-0.17, +0.09] | ev |
| C2 | Any | A | 298 | 440 | -0.63 [-0.84, -0.41] | -0.13 [-0.31, +0.06] | ev (picks) |
| C2 | Any | B | 452 | 1,511 | -0.45 [-0.62, -0.28] | -0.05 [-0.16, +0.06] | ev |
| C2 | Breakdown | A | 15 | 18 | +1.19 [+0.92, +1.54] | +1.20 [+0.66, +1.89] | low |
| C3 | Pullback | A | 210 | 261 | -0.54 [-0.85, -0.22] | -0.08 [-0.31, +0.17] | low (picks) |
| C3 | Pullback | B | 363 | 1,198 | -0.49 [-0.68, -0.27] | -0.11 [-0.23, +0.04] | ev |
| C3 | Any | B | 447 | 1,507 | -0.56 [-0.73, -0.37] | **-0.16 [-0.27, -0.04]** | ev |
| C3 | Breakdown | A | 16 | 24 | -0.75 [-1.08, -0.25] | -0.57 [-0.95, -0.01] | low |

Patterns versus the whole pool (does the pattern itself carry an edge? daily tagged average minus pool average): pullback +0.034% [-0.038, +0.101] (W_FULL), +0.076% [-0.034, +0.203] (W_M2);
any pattern +0.037% [-0.028, +0.095] / +0.058% [-0.035, +0.171]. Breakdown +0.22% (28 days) and +0.91% (13 days) are too few days to trust, and breakout is negative in the primary window on 5 days.

## Answer to the #220 question

* Shared scorer with a pattern tag or filter versus pattern-specific models: **only one pattern (pullback) has enough samples to evaluate even the shared scorer, and there the shared scorer has no edge**
  (every primary-window range includes zero; the long window shows zero or negative edges). The other three patterns cannot be evaluated at all (too few stock-days) and could not train a model (124 to 1,218 rows).
* **Multiple looks:** the JSON holds 3 candidates x 6 groups x 2 architectures x 2 windows. At a 90% two-sided range roughly 5% of cells would show "wholly above zero" by chance alone; the only such cells are the
  tiny breakdown ones (15 days, 18 picks), which fail the sample threshold and are contradicted by C3.
* **Architecture to use:** one shared scorer, no pattern routing. The Brain's M12 already treats the patterns as zero-weight context. **Recommendation (a): close #220 with this as the architecture answer.**
  Choice (b) (a pattern-specific model for pattern X, which would use the last research slot and need owner approval) is **not supported** by this evidence. Any new per-pattern idea would need a new hypothesis and
  a fresh, pre-registered test, not these exploratory numbers.

## Caveats

1. Selection-biased survivor list of 52 large caps; one local snapshot (newest session 2026-09-07 IST), unadjusted candles, local `corporate_actions` empty.
2. W_M2 has only 180 signal days (3 runs); C1 is "held out, not blind" (as in #219). W_FULL C1 was not used.
3. Patterns are recomputed, not stored historically; they use the signal-day close, so a tag is known at the signal time (no look-ahead), but production's live-run tags exist only since 2026-10.
4. Repeat rule and the 10-scored-stock rule follow #219; the "at least 5 tagged stocks" reference rule for architecture A is new here (stated above) and removes thin days.
5. Block ranges on a thinned (non-consecutive) day series for rare patterns are not meaningful below ~100 days; they are shown only where the sample threshold was met or flagged "low".
6. The #219 runner files in the code tree used here differ from the pre-registered code hashes (post-review commits); metrics reproduce #219's published pooled numbers.
7. Not done by design: any training, tuning, new candidate, promotion, mid/small caps, production access. No existing source file or frozen file was changed.
