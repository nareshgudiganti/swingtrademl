# Design: holding guidance (issue #381)

Date: 2026-12-03 (IST). Status: DESIGN ONLY, no application code. Base: `origin/main` e42c3faf.
Parent feature #230. Coordinates #229, #317, #324, #326, #330, #377, #380.
All code references are to `backend/src/swing_trade_ml/` unless noted. Nothing was checked on production.

## 1. Plain-English summary

Today the app shows a held stock with a score trail, a day count and one word (Sell, Sell half, Watch, Hold).
It does not tell you in one place: what the score was when you bought, what it is now and whether the two are
comparable, how many sessions are left, which rule applies, and when it will look again.

The proposed holding card answers six questions, each from stored data, never guessed:

1. What do I hold? Symbol, quantity, buy date and price, the original idea signal.
2. How is the score doing? Score at purchase, latest score, a day-by-day trail, each with the model name and the
   date it was computed. If the model changed, the card says "not comparable" instead of drawing a fall.
3. How is the price doing? Current price with its time, return before and after costs, target, stop, whether half
   has already been sold.
4. How long is it meant to be held? The forecast horizon and the maximum holding period shown separately, the
   session number ("session 2 of 5") and the last allowed session.
5. What should I do? One word (HOLD, MONITOR, REDUCE, EXIT) read from the rule the app already runs, with the
   rule's name and version and a plain reason.
6. When does the app look next, and when did it last look successfully?

Example rewritten from real fields (the issue's example). Case A: an automatic paper strategy whose model score
floor is 35 (`exit_confidence_for`, `services/exit_policy.py:55`):
"Score when bought 90 (model swing_classifier v7, 14 Nov). Latest score 25 (same model, finished data of 3 Dec).
Session 2 of 5. Price return -1.0%. Rule: the strategy sells when the score falls to 35 or below
(`strategy exit rule, v1`). This rule has triggered. Suggested action: EXIT at the next permitted order time.
Target and stop have not triggered."

Case B: an advisory (alert only) strategy, or a profile with no score rule:
"Score fell from 90 to 25 on session 2; this has been recorded as a warning. This profile does not sell on score.
It keeps its target (+X%), stop (-Y%) and last session (date). Suggested action: MONITOR."

Honest limit found in the code: no stored policy today says "exit on score fall on session 2 of 5". The only
score-based sell in the code is an absolute floor (score at or below the exit confidence) for automatic strategies;
the entry-relative fall (15 points) only produces a warning. See Open decisions D1 and D2.

## 2. As-built inventory

### 2.1 Fields that exist

| Need | Where it exists today |
|---|---|
| Symbol, quantity, entry price, entry time | `Position.quantity`, `entry_price`, `entry_at` (`db/models/trading.py:274,282,283`); `initial_quantity` :277 |
| Scale-out status | `Position.scaled_out_at` :281; fraction/threshold `ExitPolicy` (`services/exit_policy.py:45`, `scale_out_quantity` :145) |
| Active stop, trailing stop, original stop | `stop_loss` :291, `initial_stop_loss` :299, `highest_price` :294; trail `execution.py:1499` |
| Target | `Position.take_profit` :292 |
| Entry score | `Position.entry_confidence` :306 (set at fill, `execution.py:237`) |
| Latest score | `Position.last_confidence` :307 and newest row of `PositionScore` (`trading.py:426`, one row per position per IST day, with `model_version` :448 and `band`) |
| Score trail | `score_history.trails_for` (`services/score_history.py:139`); brain trail `services/brain_score_trail.py:52`; per-stock `StockScore` (`trading.py:453`) |
| Price and time | `Position.current_price` :314; quote time from `Quote.ts` (`api/v1/endpoints/portfolio.py:267-275`, returned as `price_as_of` :352) |
| Return | `unrealized_pnl_pct` computed in the API (`portfolio.py:356`); net charges via `Position.total_charges` :324; realised `realized_pnl` :318 |
| Day count in trading days | `held_read.day_number` (`services/held_read.py:46`): entry day is day 1; holidays and weekends skipped via `core/market_session.py:60-90` |
| 15-trading-day last day | `holdings_health.plan_last_day` (`services/holdings_health.py:228`) |
| Time stop | `ExitPolicy.time_stop_days` default 30 CALENDAR days (`exit_policy.py:41`), checked at `execution.py:999` |
| Stop / target / time precedence | `execution.exit_reason_for` (`execution.py:991`): stop, then target, then time; scale-out last (`check_exits`, `execution.py:1605-1720`) |
| Score floor sell | `ml_swing` emits EXIT when probability is at or below `exit_confidence` (`strategies/ml_swing.py:157`); acted on in `process_decision` (`execution.py:1197,1293,1308`); auto strategies sell, advisory ones alert; exit reason `SIGNAL_EXIT` (`core/enums.py:62`) |
| Score weakening warning | `confidence_decay_status` (`execution.py:884`): needs entry-relative drop of 15 points AND being in the weak zone; alert once, flag `confidence_alert_sent_at` :311 |
| Score band cue | `score_history.score_band` (`score_history.py:46`): strong / easing / weak |
| Brain holding verdicts | `HoldingWord` EXIT/REDUCE/MONITOR/HOLD (`brain/contracts.py:43-45`); rules `brain/modules/m08_decide/rules.py:150-220` (stop hit, first target, off track, careful market, lagging NIFTY); stored in `BrainDecision` (`db/models/brain.py:68`) with `horizon_days` :81, `confidence` :82, `reasons` :84, `score_source` :106 |
| Existing one-word read | `held_read.suggestion` (`held_read.py:60`): SELL / SELL_PARTIALLY / WATCH / HOLD; API `/portfolio/positions/detailed` (`portfolio.py:178-404`) |
| Exit-check health | `sell_labels.open_label` and `exit_check_health` (`services/sell_labels.py:37,62`): "SELL review required" / "Exit check unavailable"; exits switch `system_state.exits_enabled` |
| Price/bar freshness | `core/bar_freshness.assess` (`core/bar_freshness.py:132`): CURRENT / AWAITING / STALE / INCOMPLETE / MISSING with sessions behind |
| Calendar | `core/market_session.py` (`is_trading_day`, `next_trading_day`, `trading_days_between`); `core/holidays.py` NSE holiday table |
| Calibrated probability evidence | `brain/score_evidence.py` (`model_matches` :110; issue #377 made evidence model-bound); shown only for matching models |
| Alert preference and dedup kind | `alert_policy.HOLDING_WARNINGS` (`notifications/alert_policy.py:41`); one band alert per day via `PositionScore.alerted` |
| Original signal | `Order.signal_id` and `Order.position_id` link a BUY order to its `Signal` (used in `services/tester_paper.py:217`); `Signal.horizon_days` (`trading.py:145`), `Signal.model_id` :148, `Signal.confidence` :122, `Signal.features` (has `model`) |
| Execution state | `Order` rows (`PENDING/OPEN/FILLED/...`), `Position.exit_in_progress_at` :337 claim latch |

### 2.2 Fields that are missing

- A stored expiry session or maximum-hold value per position. Nothing on `Position` records the plan the position
  was opened under. Expiry is derived each time.
- A stored entry model version. `entry_confidence` is a bare number; `PositionScore.model_version` exists only from
  the first recorded day onward. The model of the entry score is available only indirectly via
  `Order.signal_id -> Signal.model_id / features["model"]` for positions opened through the bot.
- Any record of which policy or rule version applies to a position, and any "policy profile" concept (price/time
  only vs score-aware). `Strategy.params` holds only knobs (`exit_confidence`, `scale_out_*`, `time_stop_days`).
- Next-check time, last successful check time per position (only job-level last status exists in `job_runs`).
- Session-6 overdue state and its recovery state. No code marks "overdue".
- Per-position execution status read model (pending/filled/failed): orders exist, but no summary joins them to the
  holding card.
- Special/Muhurat sessions: `core/holidays.py` lists only closures; a trading session on a listed closure day
  cannot be counted (the bar-freshness comment at `bar_freshness.py:161` knows about it, the calendar does not).
- A "gross vs net" return on an open position at the current price (charges are stored for entry only).

### 2.3 Ambiguous or conflicting today

1. Horizon is not the position's own. `/positions/detailed` shows `horizon_days` of the CURRENT active model
   (`portfolio.py:210-215`, comment says so), so a re-trained model silently changes the displayed horizon.
   `BrainDecision.horizon_days` (default 15) and `Signal.horizon_days` are the per-idea values.
2. Horizon vs maximum hold: `ExitPolicy.time_stop_days` is 30 calendar days (about 20 sessions); the plan label is
   15 sessions (`held_read.TRADE_LIMIT_TRADING_DAYS`, `holdings_health.PLAN_TRADING_DAYS`); the model horizon is 5
   (v1 +2%) or 15 (brain). Three different numbers answer "how long". Project rule: do not "fix" 30 to 15.
3. Session counting differs by consumer. `held_read.day_number` counts the entry day as session 1;
   `Position.holding_days` (`trading.py:374`) and the time stop use calendar days from the timestamp, `.days`.
   "Session 2 of 5" needs one definition (proposal: the `day_number` convention).
4. Entry score vs current score sources differ. v1 `entry_confidence` is the model probability. For brain
   positions the entry number may be another kind, so `brain_position_score._baseline` (`brain_position_score.py:68`)
   uses "first score on file for the same source" as the baseline; its comparable sources are
   `model`/`combined` only. A card must label which baseline it uses (bought score vs first tracked score).
5. Score scale: stored 0-1; displayed 0-100 (score text helpers in `frontend/src/trademind/scoreText.ts`).
   Brain `confidence` is sometimes not a probability (`score_source` None).
6. Two score-model identifiers: `PositionScore.model_version` (v1: the strategy `model_name`, `execution.py:946`;
   Testing: `model[:64]`; brain: `brain:<source>`) are not one format, so "same model" needs normalisation
   (`score_history.model_name_of`, `score_history.py:169`).
7. A score-based exit differs by strategy type: auto strategies sell at the floor; advisory ones only alert;
   brain positions are explicitly not alerted on a derived warning (`portfolio.py:315`).
8. Score refresh cadence: v1 records the score inside the daily scan, tester positions via
   `held_read.score_tester_positions`, brain positions after each finished brain run. Freshness differs by book.
9. "Price age": `price_as_of` is the quote time, but exit checks run on `broker.get_ltp` (`execution.py:1671`),
   which can differ from the cached quote shown.

## 3. Proposed design

### 3.1 Principle

Guidance is a read-only view over what the existing policies already decide. It never selects its own action. It
reports which existing rule applies, whether it has triggered, and what the next permitted action is.

### 3.2 One read-only API

`GET /api/v1/portfolio/positions/{position_id}/guidance` (same ownership guard as `/positions/detailed`:
`book_for` and `_refuse_other_peoples_real_position`, `portfolio.py:857`). A list form
`GET /api/v1/portfolio/guidance?book=` returns the same object per open position for the screens. No writes, no
background job needed for slice 1: it is computed on read from stored rows (a snapshot table is a later,
optional, owner-decided step, see D6).

Shape (all values nullable with a paired `state`; nothing is ever coerced to zero):

```
{
  "position_id": 12, "book": "bot|tester|real", "symbol": "XYZ", "quantity": 40,
  "entry": {"at": ISO, "price": 100.0, "signal": {"id": 5, "type": "BUY", "model": "name:version"|null}},
  "scores": {
    "entry":   {"value": 0.90|null, "state": "ok|not_recorded", "model": "..."|null, "as_of": date|null},
    "latest":  {"value": 0.25|null, "state": "ok|stale|missing", "model": "...", "as_of": date, "age_sessions": 0},
    "comparable": {"state": "same_model|model_changed|source_changed|unknown", "break_on": date|null},
    "trail": [{"date", "score", "band", "model"}]            // existing trail, gaps preserved
  },
  "price": {"current": 99.0|null, "as_of": ISO|null, "state": "ok|stale|none",
            "return_gross_pct": -0.01, "return_net_pct": -0.012|null, "valuation_state": "live_quote|cost_only"},
  "levels": {"target": ..., "initial_stop": ..., "active_stop": ..., "scaled_out": false,
             "first_target_pct": 0.05, "scale_out_fraction": 0.5},
  "horizon": {"forecast_days": 5|15|null, "forecast_source": "signal|active_model|unknown",
              "max_hold": {"calendar_days": 30, "sessions_approx": null},
              "plan_sessions": 15, "session_number": 2, "sessions_remaining": 13,
              "plan_last_session": date, "expiry_state": "ok|approaching|expired_open"},
  "guidance": {
    "word": "HOLD|MONITOR|REDUCE|EXIT|UNAVAILABLE",
    "rule": {"id": "score_floor", "name": "...", "policy_version": "...", "triggered": true},
    "precedence_checked": ["stop", "target", "time", "score_floor", "scale_out"],
    "reason": "plain English", "evidence": [ ... ],
    "next_action": {"what": "EXIT", "when": "next permitted order time", "permitted": true|false, "why_not": ...}
  },
  "execution": {"state": "none|pending|filled|failed", "order_id": ..., "last_error": ...},
  "monitoring": {"last_successful_check": ISO|null, "next_check": ISO|null, "exit_check_ok": true|false},
  "freshness": {"computed_at": ISO, "data_as_of": ISO, "state": "current|stale|unavailable"},
  "limits": ["legacy position: entry score not recorded", ...]   // visible limitation notes
}
```

### 3.3 Guidance rules (read, never invent)

Order of evaluation, first applicable wins, mirroring `exit_reason_for` and `check_exits`:

1. Validity gate. If the price is missing or stale, or exits are switched off, or the exit job last failed
   (`sell_labels.exit_check_health`), the word is `UNAVAILABLE` with the cause, never a more aggressive word than
   the last known safe state (design principle 5: bad data never makes a decision more aggressive).
2. Stop hit, then target hit, then time stop: read from `exit_reason_for` (single source, pure function, no copy of
   the logic). Word EXIT; reason names the rule.
3. Scale-out: if not scaled out and return at or above `ExitPolicy.scale_out_at_pct`: word REDUCE (half), reading
   `scale_out_quantity`. Same as `held_read.suggestion` SELL_PARTIALLY.
4. Score rule, only if the selected policy has one and both scores are comparable and fresh:
   - Today's only such rule: floor `score <= exit_confidence_for(strategy)`; EXIT for auto strategies at the
     next scan (it acts through `process_decision`, so the "next permitted time" is the next scan or open, not
     immediately), and "alert only" wording for advisory ones.
   - The 15-point entry-relative fall produces a MONITOR warning (it is what `confidence_decay_status` already
     does); it is never worded as an exit.
   - A score under a different model or source: state "not comparable", no deterioration claim.
5. Brain-owned positions: the word shown is the latest `BrainDecision` holding word (`word`, with `overruled_word`
   if the owner made it more cautious) from the newest finished live run, with its recorded reasons.
6. Otherwise HOLD, with the running reading ("Neutral", "Still strong") taken from `position_action`
   (`execution.py:1017`) so the existing text is not rewritten.

Mapping to the four words: v1 `action_code` exit -> EXIT; alert/weak/dip -> MONITOR; scale-out -> REDUCE;
bullish/hold -> HOLD. The existing `held_read.suggestion` becomes a thin caller of the same function so the two
screens cannot disagree (slice 2).

### 3.4 Freshness and validity checks

- Price: use `Quote.ts` and compare with the session clock (`core/market_session.session`). Stale when older than
  one session outside market hours or older than the quote budget during hours (threshold is a D4 owner decision;
  proposal: reuse `bar_freshness.assess` for daily bars and the existing quote budget for live ticks).
- Score: stale when the newest `PositionScore.as_of` is behind the expected session
  (`bar_freshness.expected_session`). Missing or stale is `unavailable`, never 0 and never yesterday's number.
- Comparability: score is comparable when `score_history.model_name_of(model_version)` is equal for entry and
  latest (v1/Testing) or when the brain source `brain:<source>` is equal. A break is shown at the date it happened
  (the trail already keeps `model_version` per day).
- Legacy: positions with no entry model/signal link show "entry score model not recorded", and the entry score
  is displayed as recorded but flagged unverified. The entry score is never rebuilt from today's data.
- Calibrated probability: shown only when `brain/score_evidence.py` evidence matches the position's original model
  (#377 rules); otherwise the explicit text "chance of reaching the target: not measured for this model".

### 3.5 How "next check" is computed

Three independent clocks, take the earliest that applies and state which one it is:

1. Price/exit check: `check_exits` runs on the intraday schedule (about every minute in session); next check =
   next in-session minute, or the next open if the market is closed (`market_session.session`/`next_trading_day`).
2. Score refresh: the next scan time that scores this book (v1 daily scan; Testing: `score_tester_positions`;
   brain: next finished brain run). The scheduler times are read from the existing job table; if unreadable the
   field is null with "not known", not guessed.
3. Expiry: the plan's last session (`plan_last_session`) at its close.

"Last successful check" = newest successful `check_exits` run (`workers/job_runs`) for price, newest
`PositionScore.as_of` for score.

### 3.6 Plain-English templates (examples, not final copy)

- Triggered score floor (auto strategy): "Latest score {s} is at or below this strategy's exit level ({floor}). The
  strategy sells on this. Suggested: EXIT at the next permitted order time."
- Advisory: "Latest score {s} is below the exit level. This is an alert-only strategy, so nothing sells by itself.
  Suggested: consider selling."
- Not comparable: "The model changed on {date}. Scores before and after are not comparable, so no score fall is
  claimed."
- Expiry: "Session {n} of {plan}. Last allowed session {date}. If still open, the {time rule} applies." and, after
  the last session, "Overdue: past the planned last session ({n} of {plan}). Cause: {cause}. State: {pending /
  failed / recovered}."
- Missing data: "Today's score is not available yet, so no score-based advice is given. Price rules still apply."
- Calibration: "Score is a ranking, not a chance. Measured chance: not available for this model."

### 3.7 States

`ok`, `stale`, `missing`, `unsupported` (book or strategy type with no rule set, e.g. long-term value, which
`exit_confidence`/time stop do not govern), `legacy` (metadata not recorded), `overdue`, `error`. Each has a visible
label and cannot raise the aggressiveness of the word. Unsupported strategy types return `word: UNAVAILABLE` with
the reason, not a guess.

### 3.8 Notifications (slice-late, owner decision)

Reuse `HOLDING_WARNINGS` and the existing once-per-day `PositionScore.alerted` and `advisory_alert_sent_at`
latches. New alert types (approaching expiry, overdue, monitoring failure) need a dedup key per
`(position_id, event, session)`; if no table can hold it, that is a migration decision (D6). Each message links to
the holding card (route to be chosen in slice 3) with the same evidence object.

## 4. Safety

- Guidance is advisory and read-only. No order placement, no change to `check_exits`, `exit_reason_for`,
  `confidence_decay_status`, `ExitPolicy` defaults, sizing, stops or limits. The guidance module only imports them.
- Changing exit behaviour (for example, a score-aware early exit on session 2, a 5-session maximum hold, a score
  rule for brain positions) is out of scope for this feature and requires the owner's approval, a test, and the
  `review-risk` skill before it reaches `main`. Experimental profiles (+8%/-4%/5 sessions) are separate versioned
  profiles evaluated in #380, never defaults here.
- Unavailable data never produces a more aggressive word (principle 5). Paper only; no live trading flag touched.
- Account isolation: reuse `book_for`, `require_real_account` and the real-position guard; the real book stays
  private to its owners. Plan permissions follow `core/plan_access.py`.
- Look-ahead: guidance uses scores and prices with `as_of` at or before now; brain data is read through
  `DatedReader` only if a brain read is added (reader boundary, principle 4).
- Trial freeze: files in `backend/tests/trial_freeze.json` (check list before editing; `services/execution.py` and
  `learn.py` are candidates) are not edited by slices 1-3, which add new modules only.

## 5. Slicing plan

Preference: no schema change. Slices 1-3 need none. Slice 4 may.

**Slice 1: pure guidance core (new module, no endpoint).** `services/holding_guidance.py` with pure functions:
session number and plan expiry (reuse `held_read.day_number`, `holdings_health.plan_last_day`), comparability
(`model_name_of`), freshness classification, precedence reader calling `exit_reason_for`, `scale_out_quantity`,
`confidence_decay_status`, `position_action`; plain-English templates. Tests: table tests for the issue's
acceptance cases (90 -> 25 on session 2 under auto and advisory strategies; model change; missing/stale score;
legacy metadata; racing triggers give one word by the fixed order; -1% at expiry; holiday/weekend counting;
Muhurat unknown flagged). Files: new `services/holding_guidance.py`, new `tests/test_holding_guidance.py`.
Dependencies: none.

**Slice 2: read API and one-word unification.** Endpoint `GET /portfolio/positions/{id}/guidance` and list form;
entry-plan lookup through `Order.signal_id -> Signal`; execution state from `Order`; `held_read.describe` calls
the new function so the screens agree. Tests: ownership/book isolation (secondary users, real book), response
contract, no write side effects (assert no DB changes), unauthorized 403/404. Files: `api/v1/endpoints/portfolio.py`
(or a new `endpoints/holding_guidance.py`), `services/held_read.py`, `schemas`, tests. Depends on slice 1.

**Slice 3: card UI.** Holding card in the New look (`trademind/pages/PositionParts.tsx`,
`trademind/HeldRead.tsx`, `ScoreTrail.tsx`, `api/types.ts`): fields in 3.2, states in 3.7, plain-English copy,
no jargon (owner rule). Tests: component tests for each state; `npx tsc --noEmit -p .`; no Prettier on existing
files. Depends on slice 2.

**Slice 4: monitoring timestamps and alerts (needs owner decision D6).** Record last successful per-position check
and a dedup key for new alert kinds; link alerts to the card. Likely needs one small table or two nullable columns
(migration; owner decision). Tests: restart-safe dedup, one alert per event. Files: `db/models/trading.py` or new
model, alembic migration, `services/execution.py` alert hooks (frozen-file check first), notifications.
Depends on slices 1-2. If the owner declines a migration, ship alerts for existing latches only.

**Slice 5 (optional): entry-plan record.** Store horizon, expiry session and entry model identity at fill so legacy
gaps close for new positions (the "immutable expiry" acceptance line). Needs migration plus `review-risk`
(touches `open_position`). Depends on D7. Not required for slices 1-3.

## 6. Open owner decisions

1. D1: Which existing policy do the guidance words represent? Today the only score-based sell is the absolute floor
   (score at or below the exit level) for automatic strategies; there is no "early exit after a score fall from 90
   to 25 on session 2" rule. Confirm guidance describes the floor, or approve defining a new versioned score-aware
   profile (that is an exit-behaviour change: separate review-risk item, validated through #380).
2. D2: For advisory positions (My Holdings, Testing), should a score fall be shown as "warning only" (as proposed)
   or as EXIT wording?
3. D3: Which "how long" is the headline for each book: 15-session plan (brain, Testing), model horizon 5 (v1
   +2%), or the 30-calendar-day time stop? Proposal: show all three, label each, headline the plan session.
4. D4: Stale thresholds: how old may a price or score be before guidance is "unavailable" (proposal: one session
   for score; price follows the existing quote budget)?
5. D5: Session counting convention (entry day = session 1, as in `held_read.day_number`) and whether a day-6
   overdue state is created for the 15-session plan and/or any 5-session profile (none exists as a stored profile).
6. D6: May slice 4 add a table or columns (per-position monitoring time, alert dedup key, optional guidance
   snapshot)? Schema migrations need approval.
7. D7: May new positions store their plan (horizon, expiry session, entry model) at fill (slice 5, touches order
   path, needs review-risk), or stay derived with a "not recorded" state for old positions?
8. D8: Which new notification types are wanted (approaching expiry, overdue, monitoring failure) and are they
   covered by the existing "holding warnings" preference or a new one?
9. D9: Calendar: add special (Muhurat) sessions to `core/holidays.py` so counts are right, or leave counting
   closures only and flag the day as unknown?
10. D10: Show net-of-costs return on open positions only when an exit cost estimate exists (proposal), or always
    with an "estimate" label?
