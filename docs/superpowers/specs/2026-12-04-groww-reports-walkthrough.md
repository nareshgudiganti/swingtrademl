# Groww Tracker: Reports & charges walkthrough (#688)

All names and numbers here are fictional. Paper trading only; the report places no orders.

## What the report answers

"How much did I make on the shares I actually sold in Groww, before and after charges?"

## Cost basis and allocation

- Method: FIFO (first in, first out) over the stored buy fills of each stock, with an average-cost fallback.
- Each buy fill is a lot. A sale takes shares from the oldest lot first; a sale across two lots is split into one
  slice per lot. Profit of a slice = (sell price - lot price) x shares.
- Shares no stored buy fill covers (bought before the first stored fill) use Groww's average buy price saved with
  the sale. Those slices say "average cost", and the sale's charges are flagged incomplete (buy-side charges unknown).
- A sale with no usable cost is Pending: listed, not added into any total.
- Net = gross - estimated charges: the sale's own sell-side charges plus the buy-side charges of the lots it used,
  per share (a partial exit carries only its share of a lot's charges).
- Period = SALE execution date in IST. Open profit is a separate card valued at one close, with its date.
- Known limit: shares held from before the first stored fill are not a lot, so a sale after a newer buy takes the
  newer lot first.

## Charges (all estimated)

Source: https://groww.in/pricing, Equity delivery, read 2026-12-04. The page shows no effective date. Rates:
brokerage 0.1% or Rs 20 whichever is lower (minimum Rs 5) per executed order; STT 0.1% buy and sell; NSE charge
0.00307%; SEBI fee 0.0001%; stamp duty 0.015% on buy; GST 18% on brokerage, exchange charge, SEBI fee and DP; DP
Rs 16.5 (Groww, Rs 0 under Rs 100 debit) + Rs 3.5 (depository) per sell. Assumptions not settled by the page: DP
once per stock per sale day; the depository part at Rs 3.5; GST on the depository part. The schedule lives in one
table, `services/groww/charges.py`. Nothing is broker-verified: Groww's API has no charges endpoint.

## Walkthrough: FAKECO (fictional)

1. Recommendation: on Mon 2 Nov the app's Brain says TRADE for FAKECO. The owner follows it, so the stock's
   recommendation state is `followed` and the report shows the sale as Linked.
2. Buy fills (Groww, 2 Nov, one order): 10 shares at Rs 100 and 10 at Rs 102. Two lots.
3. Daily review: each trading day the tracker stores a mark (close, model score, Brain word) for the held stock.
   The mark is the review trail; it does not change the cost.
4. Sale 1, Tue 10 Nov: 15 shares at Rs 110 (a partial exit). FIFO: 10 from lot 1 and 5 from lot 2.
   Gross = (110-100) x 10 + (110-102) x 5 = 100 + 40 = Rs 140.
5. Sale 2, Thu 12 Nov: the last 5 at Rs 112 (full exit), all from lot 2. Gross = (112-102) x 5 = Rs 50.
6. Report for 1-30 Nov: 2 sales, gross Rs 190. Charges are estimated per sale (sell-side plus the lots'
   buy-side share) and shown beside it; net = gross - charges. Opening a row shows the buy and sell fills, each
   slice's cost and each charge line, so every number traces back to a fill. Both sales fall in November because
   the sale date (IST) decides the period, not the buy date.

Coverage: if the first stored fill is 2 Nov and the report asks for October too, the screen says "Partly covered,
trades are stored from 2 Nov". With no stored trades at all it says "Nothing to report yet". The two are different
messages.
