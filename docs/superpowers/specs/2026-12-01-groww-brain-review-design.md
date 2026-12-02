# Groww holdings: Brain review (phase 2 of #388) — short design

Status: owner chose option A on 2026-12-01 and asked to go ahead without more questions. The calls below
marked *(Claude's call)* are for the owner to check while reviewing. Builds on phase 1
(`2026-11-21-groww-sync-design.md`, PR #562), which must merge first.

## Why

Phase 1 keeps the Groww Tracker equal to the real Groww portfolio. The tracker's advice is still four fixed rules
(stop, half-out, day limit, weak score). The Brain already judges the bot's own holdings with more context (market
mode, sector, trend, how similar past trades went) and says HOLD, MONITOR, REDUCE or EXIT with a plain reason.
The owner wants that second opinion on their real Groww holdings.

## Goals

1. Once each weekday after the close, the Brain looks at every stock Groww shows as held and gives one word
   (HOLD / MONITOR / REDUCE / EXIT) and its reasons.
2. The tracker shows that next to the existing advice, owner only, with the day it was made.
3. Each day's review is kept, so the owner can see how the Brain's view changed.

## Non-goals

Charges, tax, Groww order history, period reports, statement import, in-app connect, other users (later phases
of #388). Any change to the tracker's existing advice.

## Anti-goals (a failure even if it works)

- Any write to `brain_runs`, `brain_decisions`, feature snapshots, episodes or anything the practice trial or
  Performance counts. The review must be invisible to trial metrics.
- Any change to a Brain module, the runner, the reader or a frozen file.
- Any order, any Telegram message about a holding, or change to quantities, prices or the bot's lists. (A failed
  job is reported the way every scheduled job is: the error type only, no holding details.)
- A made-up word: a stock the Brain could not judge (no prices yet) shows "No Brain view yet" with the reason.
- More aggressive than the evidence: a missing input may only make the review more cautious (Brain principle 5).

## Approaches considered

- **A. Run the Brain's existing holdings check on a "Groww book" without storing it as a Brain run (chosen).**
  A thin reader subclass (outside `brain/`) returns the Groww holdings instead of the bot's positions and no
  account numbers. The unchanged runner (`brain/runner.execute`, the same "intraday" steps the Brain runs every 15
  minutes for the bot) produces the decisions; we keep only the holding decisions and store them in a new table.
  Same rules as the bot, no Brain code change. Cost: about 30 s per run on prod, so it runs in the scheduler, never
  in a web request.
- **B. Copy the Brain's holding rules into a Groww-only function.** Fast and simple, but a second copy of the
  rules drifts from the Brain's and misses market mode, sector and track context. Rejected.
- **C. Add Groww holdings to the bot's real Brain run.** Mixes real holdings into the practice trial's records and
  changes Brain service code. Rejected by the anti-goals.

## Decided

- Holdings in scope: tracker rows with `held_state = held`, not removed, buy price > 0 and quantity > 0.
- The Brain's plan sets the levels it judges against *(Claude's call: the same numbers the Brain uses for its own
  trades, `m08_decide/policy.py DEFAULT_POLICY`)*: stop = buy price × (1 − stop_pct), target = buy price ×
  (1 + target_pct). Entry day = the row's buy date (`added_at`, IST). "Half already sold" = a recorded sale of that
  stock with the same buy date.
- Account numbers (cash, drawdown) are unknown for Groww, so the reader returns none; the Brain's own fallback then
  treats the account cautiously.
- Storage: new table `groww_brain_reviews`, one row per tracker row and market session; a re-run on the same session
  replaces that day's row *(Claude's call: display only, like the tracker's daily scores)*. Older days are never
  changed. Needs the owner's migration approval.
- Session: the last closed trading day. Nothing runs on an NSE holiday. A word is stored only when the Brain's
  decision module itself ran and the stock's price is that session's own; otherwise "no Brain view"
  (Codex review R-Q41P2-38169c7e).
- Schedule: weekdays 16:05 IST, after the 15:40 candles and the 15:50 Brain run *(Claude's call)*. Skips itself when
  Groww is not configured or nothing is held.
- Display wording reuses the app's existing Brain word explanations (`frontend/src/trademind/vocab.ts`).

## Left to the builder

Exact column sizes, log names, test fixtures, and the layout of the one extra line on each tracker row.
