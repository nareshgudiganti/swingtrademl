# M3 question: can a Brain idea ever pass sizing in a DEFENSIVE market at this account size?

Design note only, written 8 Dec 2026 (IST) by DEV-02 for roadmap Part H.
- Fictional account sizes. No production data was read. No code or rule is changed.
- The numbers come from running the real rules (`services/limits.py` `limits_for`, and the Brain risk step
  `brain/modules/m07_risk/allocator.py`) on invented accounts.

## Short answer

- **Below about ₹3.1 lakh: never.** In a DEFENSIVE market the Brain halves every position. Below this account
  size, even a perfect idea with every limit free ends up smaller than the minimum position, so it is always
  refused.
- **At about ₹10 lakh: only sometimes.** A DEFENSIVE idea passes only while at least about **₹80,000** of buying
  room is left before the halving. Buying room is the smallest of three amounts:
  - free cash;
  - the "how much may be invested" ceiling for today's market, minus what is already invested;
  - the room left in the stock's sector.
  Once the account is mostly invested, every new idea is refused for size. That matches the 8 Dec nightly run:
  69 of 71 TRADE ideas were downgraded by sizing.

## How a Brain idea is sized (plain English)

1. **Risk size.** Risk 1% of the account on a stop 4% below the entry, which is 25% of the account. That is then
   capped at the account's single-stock limit.
2. **Fit the room.** Shrink it to fit free cash, sector room and the deployable ceiling. The ceiling is a share
   of the account that depends on the market: 20% under stress, 30% weak, 55% normal, 75% strong, 85% very strong.
3. **DEFENSIVE.** Halve it, and approve at most 2 new ideas in the run.
4. **Minimum position.** If what is left is below the account's minimum position, refuse it. The message is
   "below the ₹… minimum position".

So a DEFENSIVE idea passes only when **half of (risk size after fitting the room) ≥ the minimum position**.

## Worked numbers (fictional accounts, best case: nothing invested, all room free)

| Account | Single-stock cap | Full position | After halving | Minimum position | Passes? | Room needed before halving |
|---|---|---|---|---|---|---|
| ₹10,000 | 50% | ₹2,500 (the risk size binds) | ₹1,250 | ₹4,000 | never | ₹8,000 |
| ₹1,00,000 | 25% | ₹25,000 | ₹12,500 | ₹15,000 | never | ₹30,000 |
| ₹3,00,000 | 17.8% | ₹53,530 | ₹26,765 | ₹26,928 | never (just short) | ₹53,856 |
| ₹4,00,000 | 16.0% | ₹63,876 | ₹31,938 | ₹30,051 | yes | ₹60,103 |
| ₹10,00,000 | 10% | ₹1,00,000 | ₹50,000 | ₹40,000 | yes | ₹80,000 |
| ₹25,00,000 | 8% | ₹2,00,000 | ₹1,00,000 | ₹60,000 | yes | ₹1,20,000 |
| ₹1,00,00,000 | 4.5% | ₹4,50,000 | ₹2,25,000 | ₹1,50,000 | yes | ₹3,00,000 |

The crossover is about **₹3,08,000**. Between the ladder rungs the limits blend on a log scale, so it falls
between the ₹1 lakh and ₹10 lakh rungs.

## Example: the room runs out (fictional ₹10 lakh account, "weak" market)

| Step | Amount |
|---|---|
| Deployable ceiling, weak market (30%) | ₹3,00,000 |
| Already invested (fictional) | ₹2,40,000 |
| Room left | ₹60,000 |
| Risk size, capped at 10% | ₹1,00,000, fitted to the room: ₹60,000 |
| DEFENSIVE halving | ₹30,000 |
| Minimum position | ₹40,000, so **refused** ("below the ₹40,000 minimum position") |

In this weak market, an idea can pass only while less than ₹2,20,000 is invested (₹3,00,000 − ₹80,000).
Under stress (20%, ceiling ₹2,00,000), the limit is ₹1,20,000 invested.

## What this means for M3 (options for the owner; nothing is recommended for change in M1)

- **Accept as designed.** A defensive market should mean fewer and smaller trades. Then the Brain's DEFENSIVE
  "no idea passes" is expected below about ₹3.1 lakh, and on a mostly invested larger account. The screens
  should say so in plain words, so it doesn't look like a fault.
- **Options that would let some ideas through.** Each loosens a risk rule, so each would need the owner, a
  test and `review-risk`:
  - a lower minimum position in DEFENSIVE;
  - a softer halving, such as 0.6–0.75;
  - halve only down to the minimum position instead of below it.
- **Reporting improvement, no rule change.** When an idea is refused for size in DEFENSIVE, also say how much
  room it would need ("needs ₹80,000 of room; ₹60,000 is left"). This is the honest answer to "why no trades".
- **Testing note.** The pending 100-user paper trial (M1/M3) needs accounts of at least about ₹3.1 lakh, or
  DEFENSIVE days will produce no Brain trades at all for them.

## Where in the code

- **Halving and the DEFENSIVE limit:** `brain/modules/m07_risk/allocator.py` (lines ~129-139 and ~182-199);
  the constants are in `brain/modules/m07_risk/module.py` (`DEFENSIVE_SIZE_FACTOR = 0.5`, `DEFENSIVE_MAX_NEW = 2`).
- **Ladder:** `services/limits.py` `RUNGS` and `limits_for`, with the log blend between rungs.
- **Deployable ceiling:** `services/deployable.py` `BANDS`.
- **Risk size:** 1% risk (`RISK_PER_TRADE_PCT`) over the locked 4% stop (`m07_risk/module.py` `STOP_PCT`).
