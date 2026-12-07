# #315 Review: exchange calendar and restart recovery (parent #266)

Baseline commit: `361f360c` (main). Written 2026-12-07 (IST). **A proposal for the owner to approve. No code was changed.**
Nothing here touches the frozen h05 run, its calendar or any test fixture.

## Summary (plain English)

The app decides "is the market open today?" from a hand-typed list of NSE holidays plus the rule "Saturday and Sunday are closed".

- **Weekday holidays are handled.** 2026 is on the list. The scan, prices and h05 all read it through one clock (`core/market_session.py`).
- **Special sessions are not handled.** The one-hour Diwali evening session (Muhurat) on Sunday 8 Nov 2026 passed with no support. A weekend is always "closed".
- **Closing auction (CAS) is not modelled.** The app assumes every stock trades 09:15 to 15:30 and its daily price is final at 15:40.
- **The 2027 list is a guess.** 11 of its 16 dates are marked "provisional". NSE's official 2027 list normally comes in December and must be checked.
- **Several jobs use different holiday checks.** They agree on normal days. They can differ on a special day or a missing year.
- **Restarts are partly safe.** The daily scan has a per-day record and a lock, so a restart cannot scan twice. The follow-up jobs (Brain, health check, digest) are not fully recoverable: a restart in the wrong moment can drop the digest. Nothing duplicates an order.

Proposed: one shared trading-day function, one rule for holiday guards, a small special-session table, and a restart rule for the follow-up jobs. Smallest first step: tests and a read-only check, no behaviour change.

## Current behaviour

| Area | What it does | Where |
|---|---|---|
| Holiday list | 2025, 2026 and 2027 sets. Header says "public calendars as of 2026-08-05, not the official circular". Unknown years: weekdays count as trading days (fail-open). | `backend/src/swing_trade_ml/core/holidays.py:1-12,35-51` |
| 2027 list | 16 dates, 11 tagged provisional (`:59-61,64-65,67-72`). 26 Jan 2027 is fixed (`:58`). | `core/holidays.py:57-73` |
| Trading day | weekday and not in the list. One session window 09:15 to 15:30 from settings. Bar final at 15:40. | `core/market_session.py:30-31,58-65,98-110`; `core/config.py:449-458` |
| Weekend or holiday state | `WEEKEND` for any Sat/Sun, `HOLIDAY` otherwise. No "special session" state. | `core/market_session.py:156-158` |
| Missing-year warning | Plain warning from 1 Nov for next year. | `core/market_session.py:200-212` |
| Scan target | the last session whose bar is final (15:40 on a trading day, else the day before). | `services/scan_readiness.py:61-64` |
| Scan window | starts 15:45, gives up 17:00 IST (settings). | `core/config.py:225-231`; `workers/jobs.py:729-738` |
| Scheduler | every trading job uses cron `mon-fri`; misfire grace 300 s, coalesce on. A Sunday session can never fire a job. | `workers/scheduler.py:30,34` and the `CronTrigger(day_of_week=WEEKDAYS...)` lines |
| Weekly instrument sync | Sunday 08:00 IST, no freshness check against the next session. | `workers/scheduler.py:281-288` |
| h05 | Uses `last_closed_trading_day` and `next_trading_day` from the shared clock. | `brain/lanes/h05_job.py:38,138`; `brain/lanes/h05_service.py:36,49` |

**Holiday guards differ by job** (`workers/jobs.py`):
- Live prices, exit check and order status (`:245,264,288`): `ingestion.is_market_open()`, which includes 15:30 itself (`services/ingestion.py:49-57`).
- Brain daily check (`:1425-1432`): `is_trading_day`.
- Follow-ups (`:845-860`): on a day with no session they run anyway, by design.
- Watchlist scores (`:1040-1060`) and the scan: their own session window from `scan_readiness`.

**Copies of trading-day logic outside the shared clock:**
- `brain/replay_week.py:21-22` (weekday and `is_trading_holiday`).
- `brain/modules/m01_quality/quality.py:21,40-49` (imports the shared function, so this one agrees).
- `services/experiments/rules.py:14-31`: raises `CalendarMissingError` for an unlisted year (fail-closed, the opposite of the shared clock).
- `services/market_feeds.py:29,331,380`.

**Restart behaviour today:**
- The scan keeps a per-session record in a local file (`workers/heartbeat.py:72-85`), a database lock (`workers/scan_claim.py`) and a start-up recovery job (`workers/jobs.py:594-596`). A finished session is never scanned again; a scan cut off part-way is marked `interrupted`, alerted once, and not re-run (`workers/jobs.py:615-628`).
- Follow-ups (Brain nightly, health check, digest) have a per-session state `deferred / running / done / skipped` in the same record (`workers/jobs.py:835-915`). A state of `running` or `done` is never run again (`:890`).
- Saving fills is repeat-safe: it counts rows "already stored" (`workers/jobs.py:333-346`).
- Last-run status for the Admin page is in Redis (`workers/job_runs.py`), for display only.

## Gaps

| # | Gap | Impact | Can it make a decision MORE aggressive? |
|---|---|---|---|
| 1 | 2027 holidays are mostly provisional; a wrong date counts a closed day as a trading day. | Scan finds no bar and does nothing. The 15-trading-day horizon and h05 session counts could be off by a day. | Mildly. A wrongly "open" day is fail-safe for scans, but a day counted as a session can shorten how long a trade is held in "trading days". Needs the official list. |
| 2 | No special-session support (Muhurat, a Saturday or Sunday trading day). | Weekend sessions are ignored: no scan, no exit check, no price refresh. A real session day makes a bar the app never reads. | No. It does less, not more. The cost is a missed stop check on that day. |
| 3 | No CAS window. The app treats 15:30 as the close and 15:40 as final for every stock. | A CAS stock's closing price is set after 15:30. A scan or exit check just after 15:30 may use a price that is not the final close. | Possibly. Acting on a not-yet-final close is the risk. The 15:40 and 15:45 timings already leave a gap, but that is a guess, not read from the exchange. Needs the NSE rule per stock. |
| 4 | Two or more independent trading-day copies (replay, experiments, market feeds). | They can disagree after a calendar fix. The experiments copy raises on a missing year; the shared clock does not. | No, but one copy can drift and give a wrong date in reports. |
| 5 | Holiday guards differ per job (see above). | Same day, different answers on a special day or an unlisted year. Prices job includes 15:30 itself; order placement does not. | No. All current guards fail toward doing nothing. |
| 6 | Cron is `mon-fri`. | A listed holiday still fires the job, which then exits through a guard. A special weekend session never fires. | No. |
| 7 | Weekly instrument sync (Sunday 08:00) has no check that it finished before Monday. | A failed sync leaves the stock list stale until the next Sunday. | No. |
| 8 | Follow-up restart gap: `running` is final. If the worker restarts while the digest is `running`, it is never retried that day. `done` is also written in a `finally` (`workers/jobs.py:864-867`) even if the body logged an error. | The day's digest, health check or Brain run can be silently lost. No duplicate orders. | No. |
| 9 | Fills: captured by a repeat-safe job, but there is no recorded "fills captured for session X" step before the digest. "Restart after fills, before digest" is unproven by a test. | Digest could show before fills are saved, or not at all. | No. |
| 10 | The scan's own `interrupted` rule means a part-way scan is not re-run. | A crash leaves the day unscanned. Safe, but needs the owner's slot decision (the code comment already says so). | No. |
| 11 | Job last-run data is in Redis and the scan record in a local file. Two stores, no shared per-job checkpoint. | A cleared file loses the "already scanned" record. The code treats it as "not started"; whether that can repeat signals is not proven here. | Only if the file is lost after a scan wrote signals. Needs a test to prove it does not. |

## Proposed change

Options:
- **A. Do nothing.** Keep the list and the guards. Low cost; gaps 2, 3, 8 stay.
- **B. Shared-clock cleanup (recommended).** Keep the same behaviour for existing days, then add the missing parts in small steps.
- **C. Full session timetable object.** One class holds holidays, special sessions and CAS per stock. Largest; do only after B proves the shape.

Recommended: **B**, in this order, each step its own PR:
1. **Check the list.** Compare the 2027 list to NSE's official circular when it is out (December). Add a test that fails if any 2027 date is still tagged provisional on 1 Jan 2027. No behaviour change.
2. **One shared trading-day function.** `replay_week`, `experiments/rules` and `market_feeds` call `core.market_session`. A test checks that all of them agree for every date in 2026 and 2027.
3. **Uniform holiday guard.** One helper `session_is_open(now)` used by every job guard. The 15:30 inclusive-or-not rule is written once. Same answers as today on normal days (tests prove it).
4. **Special sessions.** A small table of `{date: [(open, close), ...]}` for sessions on weekends or with different hours (Muhurat). Cron changes from `mon-fri` to every day, and each job asks the clock. Fail-closed: an unlisted weekend stays closed.
5. **CAS.** Store per-stock CAS applicability from the NSE list; compute "final close" from the stock's own close time. Until then, keep 15:40 and say so.
6. **Restart rules.** Follow-ups: a `running` older than a set time with no lock holder becomes `interrupted`, alerted once, and the digest is re-sent only if it never recorded `sent`. Digest and fills each write a `done` marker per session. Fills job is run before the digest and is already repeat-safe.

**Smallest first step:** step 1 plus the agreement test from step 2 (tests and the plain list check, no change to any decision).

Anything that changes the calendar the frozen h05 run reads (steps 3 to 5) waits for the owner's decision and must show unchanged h05 outputs for the frozen window (to 28 Jan 2027).

## Acceptance cases

| # | Case | Expected |
|---|---|---|
| 1 | Normal session (Tue, listed trading day) | Open 09:15, close 15:30, bar final 15:40, scan target = that day from 15:45, follow-ups run once. |
| 2 | CAS-eligible stock | Final close taken after the stock's auction ends; scan and exits do not act on it before then. |
| 3 | Non-CAS stock | Unchanged: final at 15:40. |
| 4 | Exchange holiday on a weekday (e.g. 24 Nov 2026) | Every job guard says closed; no scan, no price job, no exit check; follow-ups follow their rule; same answer from every trading-day function. |
| 5 | Weekend special session (Sun 8 Nov 2026, published hours) | Clock says open only inside the published hours; jobs for that session fire; next trading day and "last closed day" count it. |
| 6 | Restart after fills, before the digest | Fills saved once, no duplicate rows; digest sent once; no duplicate order or signal. |
| 7 | Restart mid-scan | Marked `interrupted`, one alert, no second scan, no duplicate signals (already so; test it). |
| 8 | Restart while a follow-up is `running` | Not stuck: becomes `interrupted` with an alert, and a digest not yet sent is sent once. |
| 9 | 2027 official list differs from provisional | The shared list is replaced; the agreement test passes; no provisional tag remains; h05 outputs for the frozen window are unchanged. |
| 10 | Year missing from the list | Warning shown from 1 Nov; behaviour (weekdays count) documented; all copies agree. |

## What needs the owner

1. **Approve this proposal** (option B and the step order) before any code.
2. **Confirm the official 2027 NSE holiday list** once published, and who checks it. It is the owner's source of truth, not a guess.
3. **h05 frozen calendar:** may any change to the calendar functions land while h05 runs (to 28 Jan 2027)? Suggested: only if h05 outputs are proved identical; otherwise after the window. Only 26 Jan 2027 falls in the window and it is fixed.
4. **Special sessions:** may the app trade or exit on a Muhurat-type session, or only record it? Decisions may only move toward caution, so the default is record and show, no new buys.
5. **CAS:** accept 15:40 as the working assumption until the per-stock NSE list is added?
6. **Scan recovery slots** after 17:00 (the code leaves it to the owner).
7. **Restart rule for the digest:** resend once if it never recorded as sent, or never resend?

## Out of scope

Candle-arrival timing and provider publication latency (#316, #357); model, strategy, sizing, stops and risk limits; live trading; production checks; changes to CI or the frozen trial fixtures; the Groww sync; instrument master changes beyond a freshness check.
