# #464 Part B: split and bonus prices. Owner decision packet

Written 8 Dec 2026 (IST) by DEV-02, against `main` `1361961e`. Plain English first; file details after.
Nothing in this packet changes scoring, trading or any frozen file. It asks for decisions.

**Status (12 Dec 2026, IST):** on 11 Dec the owner signed off E7 with the unadjusted prices as an accepted limitation
and a dated fix plan (owner comment on #464). The decisions below are carried out by that plan, one step at a time,
each frozen-file step with its own freeze approval.

## The problem in one paragraph

When a company splits its shares (say 1 share becomes 2), the share price halves overnight, although the
company is worth exactly the same. We store prices as traded, so our history shows a 50% "crash" on that day.
The model reads that fake crash. Short-term filters keep v1 from buying for about 20 trading days, but the
long-term inputs (200-day average, 52-week high and low) stay wrong for up to a year. In a test, a stock
split 40 days earlier is bought on a distorted score. The Brain's data-quality check also stays quiet about it.

## What is already done (on main)

- **#247 verification (PR #468, `docs/verification/247-corporate-actions-inputs.md`)** found the problem and
  pinned it with two tests that are expected to fail until it is fixed. It also confirmed what works:
  - open positions are rescaled correctly on a verified split or bonus (findings a1, a2);
  - training and scoring use the same 53 inputs (b1).
- **#464 Part A (PR #577):** an admin page "Split prices" lists every stock whose stored prices still carry
  an unadjusted split or bonus, and for how many more trading days its scores may be distorted. Read-only.
- **New in this branch (`feat/464-partb-adjusted-prices`): the adjusted-price helper.** It is built and
  tested, but nothing calls it yet. It is `backend/src/swing_trade_ml/services/adjusted_prices.py`:
  - it returns a stock's history with every price before a split divided by the split factor, and volume
    multiplied by it;
  - it adjusts only when the stored price drop matches the recorded ratio. A wrong or missing ratio leaves
    prices as they are;
  - it handles splits and bonuses only, never dividends;
  - it never looks past the run: no later prices, and no corporate-action record entered after the run's
    own time (`known_at`, the Brain reader's rule). A caller that only has a date gets the end of that day,
    India time;
  - a split and a bonus on the same day are combined into one factor, and only adjusted when both ratios
    are recorded;
  - it writes nothing. It sits next to the v1 tables, as CLAUDE.md principle 8 requires.

## Decisions for you

Each fix point is a **trial-frozen file**, so each needs your freeze approval through your approval tool.
Developers never run that tool. The decisions are independent: you can approve some and not others.

| # | Decision | What changes for you | Recommendation |
|---|---|---|---|
| **D1** | **Brain quality check: stop excusing split days that still carry the raw drop** | A stock whose stored prices still show the split drop gets a lower data-quality score and a plain note ("prices not adjusted for the 2-for-1 split on …"). The Brain gives it fewer or no ideas until the history is clean. | **Approve.** It only moves toward caution. |
| **D2** | **Brain reader: excuse only splits and bonuses, not dividends** | Today any recorded corporate action, dividends included, excuses a big one-day move. After the fix, a 20%+ move on a dividend day is flagged like any other jump. | **Approve.** Small; only moves toward caution. |
| **D3** | **Brain reader: do not read corporate-action records entered after the run time (look-ahead)** | **This breaks a core rule today: no run may see the future.** The list of "excused" days is read with no date limit, so a replay of an old day can use a record typed in later. The nearby event read already has the limit; this one was missed. After the fix, a replay sees only what was known at the moment that run happened. Live daily runs barely change. | **Approve.** It removes a look-ahead leak. |
| **D4** | **v1 scoring, cautious option: no BUY while an unadjusted split is inside the stock's 252-day input window** | A recently split stock is skipped by v1 (HOLD with a plain reason) for up to a year, unless its stored history gets restated. Fewer v1 candidates; no model change. | **Approve.** Decisions only move toward caution. |
| **D5** | **v1 scoring, full option: feed adjusted prices to the model** | Every affected stock's score changes. The models learned on raw prices, so feeding adjusted ones is a train/serve change. | **Hold.** Do it together with a retrain, as its own approved change. |

## For each decision: the frozen file and the exact behaviour change

**D1: `brain/modules/m01_quality/quality.py` (with `module.py` wiring)**
- **Today (lines 96-101):** a big move on any recorded corporate-action day is dropped from the spike list,
  with no issue recorded.
- **After:** on a split or bonus day, a step that matches the ratio is reported as "unadjusted history",
  with a penalty and a plain note. A step that does not match stays excused, as now.
- **Needs from the reader:** the ratio, not just the date (see D2).

**D2: `brain/reader.py`, `action_days` (lines 189-200)**
- **Today:** it returns every `upcoming_events` row with `kind == "corporate_action"`, dividends included.
- **After:** it returns split and bonus days only, each with its ratio. It reuses `parse_event_ratio` /
  `ratio_from_action`, which already ignore dividends; the new helper uses the same rules.

**D3: `brain/reader.py`, `action_days` (same lines)**
- **Today:** there is no `created_at` bound. `event_rows` beside it has `UpcomingEvent.created_at <= self.as_of`.
- **After:** exactly the same bound as `event_rows`: `created_at <= self.as_of`. The reader's `as_of` is the
  run's own moment (a date and time), not a whole day, so a replay of the 16:05 IST run does not see a
  record entered at 22:30 IST that evening. One reader, one rule.
- **The helper already follows it:** `load_adjusted_bars(..., known_at=<run time>)` uses
  `created_at <= known_at`, tested both ways: entered at the run instant (known) and at 22:30 that evening
  (not known).
- **Separate decision because:** it is a look-ahead fix, independent of D1 and D2.

**D4: `strategies/ml_swing.py` and `ml/predict.py`**
- **Before a BUY:** ask the Part A detector (`split_adjustment.find_split_steps`, filtered to this stock)
  whether the last 252 sessions hold an unadjusted step. If they do, HOLD with a plain reason.
- No model, input or threshold change.

**D5: `ml/predict.py` and `ml/features.py` inputs**
- Build the inputs from `adjusted_prices.load_adjusted_bars` instead of raw candles.
- Only together with a retrain on adjusted history and a fresh model evaluation.

## What the two existing expected-failure tests prove

Both are in `backend/tests/test_corporate_actions_inputs.py`. Each is marked "must fail". When a fix makes one
pass, the test suite goes red until the mark is removed, so a fix cannot land silently.

| Test | Fixed by | When it passes, it proves |
|---|---|---|
| `test_a_stock_with_a_split_step_in_its_feature_window_must_not_be_bought_on_distorted_inputs` (line ~158) | D4 | a stock split 40 sessions ago is not bought on its distorted 95% score |
| `test_a_split_sized_step_on_a_recorded_split_day_should_still_be_reported_as_unadjusted_history` (line ~176) | D1 (+ D2 for the ratio) | the Brain's quality check reports raw split history instead of excusing it |

The fixes also need these test changes:
- **D2:** `test_the_brain_excuse_list_holds_every_recorded_corporate_action_not_only_splits_and_bonuses`
  (line ~182) records today's behaviour, and changes to the new rule.
- **D3:** needs a new test: a record entered after the run time (even later the same day) must not excuse a move.
- Every D-change also runs the `review-risk` skill (D4 touches buy decisions) and an independent review.

## Evidence for the helper (this branch)

- **`backend/tests/test_adjusted_prices.py`: 21 tests**, fictional symbols `ZZADJ*` and invented prices.
  - Written first. They failed (module missing), then passed. The 6 tests added after review #756 also failed
    first, then passed.
  - **They cover:**
    - an unadjusted split (prices / 2, volume x 2, bars from the ex-date unchanged);
    - history that is already adjusted, a mismatched ratio, and an unrecorded ratio (all left unchanged);
    - a bonus;
    - two splits compounding;
    - a split and a bonus on the same day, combined (and left unchanged if one ratio is missing);
    - nothing after as_of used or returned, and the input not modified;
    - from the database:
      - India day, not UTC day;
      - a record entered after the run time is ignored, even later the same evening;
      - a record entered at the run instant is known;
      - date-only callers count the whole day;
      - the active NSE listing is read, not a same-symbol BSE row or an inactive listing;
      - the event-text fallback;
      - dividends never adjust;
      - no writes.
- **Mutation check.** Each of these planted bugs makes tests fail:
  - removing the `created_at` bound;
  - using the UTC day;
  - adjusting regardless of the detector;
  - cutting off at the start of the as_of day instead of its end;
  - `<` instead of `<=` for the run time;
  - ignoring the run time;
  - dropping the NSE filter;
  - not combining a same-day split and bonus.
- **Reuse, not a copy:** the event read and the "known by" cutoff are Part A's own (`split_adjustment._events`,
  `_known_cutoff`). `_events` gained optional `symbol`, `since` and `known_at` arguments; their defaults keep
  the admin page as it was. One change shows on the admin page: a split and a bonus on the same day are now
  two lines, where one used to overwrite the other.
- **Related tests: 135 passed, 2 xfailed.** That is the helper, `test_split_adjustment.py`,
  `test_corporate_actions_inputs.py`, `test_split_check.py`, `test_corporate_action_accounting.py`,
  `test_admin_console_every_route.py`, `test_trial_freeze.py` and `test_lane_freeze.py`. The 2 xfails are the
  two #464 tests above, still failing as expected. **No frozen file changed.**

## Risks

- **Fewer ideas.** D1 and D4 make split stocks sit out for up to 252 sessions while history stays raw.
  The Part A admin page shows which stocks and for how long.
- **A wrong ratio in an event text.** The helper and the detector act only when the stored drop matches the
  ratio within 15%, so a wrong ratio leaves prices unchanged ("unclear") instead of rescaling them.
- **No migration and no new table.** Adjusted prices are computed on read. A stored table is only worth a
  migration if the read cost shows up in the daily run. It does not today: hundreds of stocks, few events.
