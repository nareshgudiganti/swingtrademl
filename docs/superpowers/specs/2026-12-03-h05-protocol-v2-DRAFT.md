# h05 protocol v2 — corrections to the v1 text (DRAFT)

Status: **UNSIGNED DRAFT, 2026-12-03. The owner decides.** Written after the h05 trial ended (issue #342).
The signed v1 file (`2026-10-30-h05-protocol-v1-DRAFT.md`) and the hashed protocol text in
`backend/src/swing_trade_ml/brain/lanes/h05_protocol.py` are **not edited**: the hash identifies the signed protocol.
This file only records what v2 would say. Nothing here changes a verdict, a cost charged, or any run already made.

## 1. Corrected cost totals (text only; the code already charges the right amounts)

v1 section 8 states the round trip as "about 58 / 78 / 88 bps" (large / mid / small) and the Rs 15.93 depository charge
as "about 15.9 bps of a Rs 1,00,000 order". Both are wrong in the text. Rs 15.93 on Rs 1,00,000 is 0.01593%, which is
**about 1.6 bps**, not 15.9 bps (the wording slip is a factor of ten; v1 section 8 later gives the right flat-price
figure of -0.438% for large caps).

Round trip, bps of notional, for a Rs 1,00,000 order:

| Item | Large | Mid | Small |
|---|---|---|---|
| Slippage, two sides (10 / 20 / 25 per side) | 20 | 40 | 50 |
| Taxes (buy 11.9 + sell 10.4) | 22.3 | 22.3 | 22.3 |
| Depository (Rs 15.93 flat on the sell) | ~1.6 | ~1.6 | ~1.6 |
| **Total** | **~44** | **~64** | **~74** |

v2 wording: "Depository charge: rupees per sell order, flat (about 1.6 bps of a Rs 1,00,000 order)" and
"Round-trip cost, approx.: about 44 / 64 / 74 bps". The higher-cost sensitivity line is unchanged.

## 2. Matured signal day: "eligible" or "scored"? (owner chose Option A, 3 Dec 2026)

**Owner decision, 3 Dec 2026 (IST): Option A.** The v2 text says "scored"; the code stays as it is.

v1 section 6 (U2) says a day counts as a matured signal day "when at least 10 stocks were **eligible** and at least one
counted pick has a finished outcome". The code (`h05_report.group_series`) counts the day only when at least 10 stocks
were **scored** that day (a scored stock is an eligible stock that also got a usable score and finished data), and
then the day must also have a counted pick and pool with finished outcomes. Text and code differ.

**Option A: change the text to "scored" (code stays as it is).** The 40-day minimum then means 40 days with at least
10 stocks actually scored. No code change, no change to any figure already reported. Stricter evidence: a day with 12
eligible but only 6 scored does not count.

**Option B: change the code to count eligible stocks.** Matches the old text. Needs a code change and a new
test, would let more days count (days where many stocks failed scoring), and changes the matured-day counts and
possibly which runs reach 40 days. It would also change how the SELECTION and ECONOMIC verdict series are built.

**Recommendation: Option A.** It matches what was actually run, keeps the figures comparable with every report
already produced, needs no behaviour change, and the "scored" rule is the safer one (a day is evidence only if the
comparison pool was really measured, which fits the "decisions only move toward caution" rule).

## 3. Reporting fixes shipped alongside (code only, not protocol text)

- The random-five range is now "not measured" (empty) when no day has a usable pool, instead of [0.0, 0.0].
- The random-five draws put each day's pool and the pool list in a fixed order before the seeded sampling, so the
  database row order cannot change the range. This is a reporting comparison only and never decides a verdict.

Sign-off: not signed. The matured-day choice (Option A) is recorded above. Signing v2 and accepting its hash is a separate owner step.
