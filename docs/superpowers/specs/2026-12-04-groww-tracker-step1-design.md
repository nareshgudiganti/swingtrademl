# Groww Tracker step 1: refresh-only, today's fills, what to do today (#630)

Owner decisions 2026-12-04 (review page "Groww Tracker Redesign", decisions D1–D7). Follows #388 phases 1–2.

## Why

The owner trades in the Groww app and wants the tracker to follow it with no bookkeeping: press Refresh (or let
the 15:35 sync run), see every holding in one table, read "what to do today" at the top, act in Groww.
Today a first sync waits for "Confirm all suggestions", a sale waits for a typed sell price, and a stock sold
today still shows as held until settlement (seen 4 Dec: the Groww app showed 6 holdings and 2 sell orders,
the holdings API still returned 8).

## Goals

1. Each sync also reads the day's Groww orders and their fills (GET `/v1/order/list`, `/v1/order/trades/{id}`).
   Verified 4 Dec on the owner's account: orders placed by hand in the Groww app are listed, EXECUTED, with
   one or more fills per order, each with its own `groww_trade_id`.
2. Every fill is stored once (unique `groww_trade_id`) and used once: a sell fill becomes one sale record with
   its exact price and date; repeating a refresh never adds a second sale or moves the quantity twice.
3. Shown quantity = Groww holdings + fills the holdings do not show yet. A stock sold today leaves the table the
   same day; when the next snapshot catches up (settlement), nothing changes again.
4. A holdings drop with no fill to explain it stays **pending** ("sold, price not known yet"). No price is
   guessed (D1 A modified). A fill found later settles it.
5. A Groww stock that matches exactly one NSE stock is added without a confirm step. A stock the app cannot
   identify still asks. An empty Groww answer still asks "do you hold nothing?".
6. Buy date: a stock first seen without a buy fill shows "buy date unknown" and its day-15 exit is paused
   (D4 D). A buy fill gives the real date. Backfill from a Groww report comes later (D4 C).
7. "Add stock I bought" is removed (D5 B). Rows already added by hand stay visible.
8. From day one the app saves: every fill, the recommendation a buy is linked to (D6 A modified), and each
   held stock's daily close, model score and Brain word.
9. "What to do today": plan rules first (−4% stop, half out at +5%, +8% target, day 15), then the Brain's
   word (D2 A); Brain words after the 16:05 review, prices on every refresh (D3 A). The model score is shown
   as a 5-day-model warning only and never on its own says sell (D7 A).

## Non-goals and anti-goals

- No orders. Only GET on the two read-only order endpoints is added to the client's allow-list; create,
  modify and cancel stay blocked.
- Nothing in trading, sizing, exits or the bot's Brain run reads these tables (display only, owner only).
- Never a guessed sell price, never a sale counted twice, never a stock "sold" because a Groww call failed.
- Reports by period (step 2) and charges (step 3) are out of scope; the fill history saved here feeds them.

## Approaches considered (fills vs holdings)

- **A. Settlement by matching (chosen).** For each stock, walk its recent fills in time order from the
  holdings quantity Groww showed before the first fill. A fill counts as already in the holdings when the
  current snapshot has moved at least that far; the rest are "not yet in holdings" and are added to the
  shown quantity. Works for repeated refreshes, next-day catch-up, partial sales and late fills.
- B. Fixed T+1 rule (a fill is in the holdings from the next trading day). Simple but wrong whenever the
  holdings update earlier or later than expected; the 8 → 6 case breaks on a morning refresh.
- C. Trust fills only, ignore holdings after the first sync. Drifts on corporate actions, transfers and any
  missed day.

## Decided

**Settlement matching (per ISIN, CNC fills from the last 7 days, oldest first).** Base = the holdings
quantity in the latest complete sync before the first fill. If there is none, a same-day snapshot is used:
for a sell its quantity (a sale is never settled the same day); for a buy its quantity minus Groww's
`t1_quantity`. If the first snapshot is from a later day, the fill is taken as already in the holdings.
Then `expected += fill`; a sell is settled when holdings ≤ expected, a buy when holdings ≥ expected; the
first unsettled fill and every later one are "not yet in holdings". Shown quantity = holdings + their sum.

**Fills.** New table `groww_fills` (unique `groww_trade_id`; order id, ISIN, symbol, side, product, quantity,
price, traded time, IST trade date, first sync, linked sale and tracker row). A fill fetch failure never fails
the holdings sync: the sync records `fills_status` = failed and the shown quantities simply have no "sold
today" correction until the next refresh.

**Sales.** Each unlinked CNC sell fill for a tracked stock becomes one `user_watchlist_sales` row: sell price
and date from the fill, buy price and date from the tracker row, `entry_source` = groww. The existing pending
count (Groww drops minus recorded sales) then shows only drops no fill explains.

**Buy date and recommendation.** New columns on `user_watchlist_items`: `buy_date_known`,
`rec_brain_decision_id`, `rec_signal_id`, `rec_state` (followed / own_pick / unknown). A buy fill sets the
date (known). The link is the latest Brain TRADE idea and the latest BUY signal for that stock in the
5 trading days up to the buy date; either one makes it "followed". Unknown buy date → "unknown".

**Daily marks.** New table `groww_daily_marks` (item, session date, close, quantity, model score and model
name, Brain word; unique per item and day), written by the 16:05 job after the Brain review.

**Action.** The tracker answer gains `action` {kind, shares, reason} worked out on the server from the rules
above, so the page and tests share one definition.

## Left to the builder

Exact wording, column order and styling on the page; batching of the order and trade calls (rate limit
20/s); how many days of fills to scan (7 is the starting value).
