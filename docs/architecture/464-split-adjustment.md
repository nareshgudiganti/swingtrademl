# #464 Split and bonus adjustment: design note and frozen-file change list

Status (updated 12 Dec 2026, IST): Part A built (read-only). The Part B helper (#756) is merged, and it feeds no score
or price; only the stock profile's "price history not yet adjusted" flag reads it. On 11 Dec 2026 the owner signed off
E7 with this as an **accepted limitation**: production prices are stored as traded, not adjusted for splits or bonuses,
so a split or bonus can look like a sudden price drop in older history and in anything computed from it. The dated fix
plan (steps 0-4, 15 Dec 2026 to late Jan 2027) and its approval limits are in the owner's sign-off comment on #464;
steps 1-3 each still need their own freeze approval. Written 1 Dec 2026.

## The problem in one paragraph

Stored daily prices are raw. On a split or bonus ex-date the price falls by the action's ratio (for example
halves on a 2-for-1 split) although nothing happened to the company. The model inputs read that fall as a
crash. The 5-day-fall and 20-day-volatility filters hold the stock back for about 20 sessions, but the long
inputs (200-day average, 52-week high and low) stay wrong for up to 252 sessions. So a stock split 40 sessions
ago can be bought on a distorted 95% score. Volume is distorted the same way, the other direction.

## What Part A adds (no frozen file touched)

- `services/split_adjustment.py`: a pure detector (`parse_event_ratio`, `ratio_from_action`, `classify_step`,
  `assess_event`) and a read-only DB wrapper (`find_split_steps`, `build_split_report`). Ratios come from the
  `corporate_actions` table first, then from the `upcoming_events` text. Only split and bonus count; dividends do
  not. Bounded by `as_of`: no event stored after that day, no later ex-date, no later candle.
- `GET /api/v1/admin/console/split-steps` (admin + MFA): lists stocks whose last 252 sessions hold an
  unadjusted step, in plain English, for example "RELIANCE: 2-for-1 split on 12 Nov 2026; stored prices are not
  adjusted, so its scores may be distorted for about 212 more sessions." Nothing reads it in scoring or trading.

## Where adjusted prices should live (CLAUDE.md principle 8)

**Recommendation: compute on read. No new table and no migration.** The ratios are already stored
(`corporate_actions`, `upcoming_events`), and the adjustment is cheap: for each unadjusted step found by the
detector, divide every price before the ex-date by the factor and multiply volume by it. A Brain-only helper
(for example `brain/adjusted.py`, called from `DatedReader` when it loads bars) does this on the fly. v1 tables
and the v1 trading path stay untouched. A stored `adjusted_candles` table would only be worth a migration
(owner approval) if the read cost shows up in the daily run; it does not today (hundreds of stocks, a few events).

Risk: a wrong ratio in an event text would rescale history wrongly. The detector applies an adjustment only when
the stored step matches the ratio within 15%, so a wrong ratio leaves the prices as they are (status "unclear").

## Frozen-file changes the owner is asked to approve (Part B)

| File | Change | Recommendation | Risk (one line) |
|---|---|---|---|
| `brain/modules/m01_quality/quality.py` (+ `module.py` wiring) | On a recorded split day, a step that matches the ratio is reported as "unadjusted history" (an issue and a lower quality score), instead of being silently excused. A step that does not match stays excused as now. | **Approve.** Only moves toward caution; flips xfail 2. | More stocks marked lower quality for up to 252 sessions, so fewer Brain ideas while history stays raw. |
| `brain/reader.py` | `action_days` passes the split/bonus RATIO with each date (for the check above) and excuses only split/bonus, not dividends. Also bound it by `created_at <= as_of`, like `event_rows` already is (today it reads every row ever stored, a small look-ahead). | **Approve.** | A dividend day with a real 20%+ move is now penalised as it should be; no other behaviour change. |
| `strategies/ml_swing.py`, `ml/predict.py`, cautious option | Before a BUY, ask the detector whether this stock's last 252 sessions hold an unadjusted step; if yes, HOLD with the plain-English reason. Needs a per-stock call (`find_split_steps` filtered by symbol). | **Approve this first.** Decisions only move toward caution; flips xfail 1; no model change. | A split stock is skipped by v1 for up to a year after its split, so fewer candidates. |
| `strategies/ml_swing.py`, `ml/predict.py`, full option | Feed adjusted prices into `build_features` for scoring. | **Hold.** The models were trained on raw prices with these steps in them, so adjusted inputs at score time would differ from training (a train/serve change). Do it together with a retrain, as its own approved change. | Changes every affected stock's score and needs model re-evaluation. |

Part B also removes the two strict xfails in `tests/test_corporate_actions_inputs.py` (lines ~151 and ~170),
replaces the dividend observation test with a test of the new rule, and runs the `review-risk` skill because
it touches buy decisions. `trial_freeze.json` is updated only through the owner's approval tool.
