# M3: why is every Brain practice idea "blocked by limits"? (analysis, no rule changed)

Written 8 Dec 2026 (IST) for the Feature Manager, follow-up to the DEV-02 note in draft PR #758.
Analysis only. It changes no sizing, limit, stop or order code, no frozen file and nothing in production.
All numbers come from running the real code on fictional accounts: `backend/scripts/analysis/m3_sizing_simulation.py`
(re-run: `PYTHONPATH=src python backend/scripts/analysis/m3_sizing_simulation.py`). Only database reads are faked.
The test `backend/tests/test_m3_sizing_characterization.py` pins today's behaviour (5 tests).
Production was not read. The account figures are the ones the Feature Manager supplied (8 Dec, about 18:50 IST).

## Short answer

1. **DEV-02's "69 of 71 refused by sizing" is not what the code does at the production numbers.** With the 8 Dec
   account (Rs 9,73,058, room Rs 3,55,636, regime normal) and the code's default `risk_based` sizing, the real
   allocator approves **2** ideas and refuses **69 with `DEFENSIVE_LIMIT`**: the rule "in a DEFENSIVE market only the
   2 strongest new ideas are approved a run" (`allocator.py:130-139`). 71 minus 2 is the 69. It is a count cap, not a
   size rule. DEV-02's size arithmetic (halving, minimum position, about Rs 3.1 lakh) is correct as a rule, but it
   is not what blocked these ideas.
2. **The only way to explain 252 of 252 blocked is that the top 2 fail too, and one mechanism does that for every
   idea, every day, at any account size: `POSITION_SIZING_MODE=fixed_amount`.** In that mode v1 sizes a position
   at the minimum position (`risk.py:477-482`: `ceil(min_position / price)`), M07 then halves it in DEFENSIVE
   (`allocator.py:183-185`) and demands the full minimum (`allocator.py:187-201`). Half of the minimum is always
   below the minimum, so **no DEFENSIVE idea can ever pass, at Rs 5 lakh or Rs 5 crore, with an empty book.**
   This holds only while `FIXED_POSITION_AMOUNT_INR` is below 2 x the minimum position (true at today's Rs 10,000, where the target is lifted
   to the minimum, `risk.py:477-482`). If the flat amount were set at or above 2 x the minimum (about Rs 79,400 at Rs 9.73L), the order would
   be big enough to survive the halving and DEFENSIVE ideas could pass, subject to the other limits.
   Simulated: 0 of 71 pass, all 71 refused `DEFENSIVE_SIZE`, amount Rs 20,000 against a Rs 39,703 minimum.
   The binding rule is the **stack** of v1's "size exactly at the floor" and the Brain's "halve it".
3. **Is production on `fixed_amount`? Probably, but it must be confirmed.** Project memory records that prod `.env`
   had `POSITION_SIZING_MODE=fixed_amount`, `FIXED_POSITION_AMOUNT_INR=10000` set around 24 Aug 2026 and that the
   27 Sept fix only lifted the flat target to the minimum position (`risk.py:467-485`), so the setting is likely still
   on. Supporting hint: the 5 open positions average Rs 35,900 (179,546 / 5), close to the Rs 39,703 minimum, where
   `risk_based` sizing at this account would size each near the Rs 99,037 single-stock cap. I did not read `.env`.
4. **Second, independent reason that would also leave 0 counted ideas even under `risk_based`:** M07 spends its
   2 DEFENSIVE approvals on the 2 strongest of all ~71 liked stocks, before M08 applies its later gates
   (sector gate, playbook, uptrend, negative expected result: `m08_decide/rules.py:89-155`). Whichever approved stock M08
   then waits on is lost, and the 69 refused ones that survive M08 are exactly the "blocked" ones. Today the sector
   and playbook gates are off in code (`config.py:270-271`); the owner's top-5-sector decision may have them on in prod.
5. **Evidence is still accumulating, but slowly and not toward the gate.** Blocked ideas are recorded as BUY with their
   stop and target and scored to an outcome like any other (`ml/predict.py:346-391`, no look at the blocked tag), reported as
   `brain_finished_blocked`. They never count toward the 30 (`compare.py:31`, `COUNT_BLOCKED_TOWARD_GATE = False`).

## How to tell which of the three explanations is true (read-only, no code change)

The `Signal` only stores `blocked_by_risk_limit = "BRAIN_RISK_CHECK"` (`strategies/brain.py:160`), not the rule. The
rule is in the stored brain decision text. One read-only query on the brain decisions (needs the owner's go for a production read):

```sql
SELECT date(r.as_of AT TIME ZONE 'Asia/Kolkata') AS day,
       CASE WHEN d.downgrade_reason LIKE '%only the % strongest%' THEN 'DEFENSIVE_LIMIT (2-idea cap)'
            WHEN d.downgrade_reason LIKE '%minimum position%'     THEN 'size below minimum'
            ELSE left(d.downgrade_reason, 60) END AS why, count(*)
FROM brain_decisions d JOIN brain_runs r ON r.id = d.run_id
WHERE d.kind='idea' AND d.downgraded_from='TRADE' AND d.word='WATCH' AND r.as_of >= '2026-12-04'
GROUP BY 1,2 ORDER BY 1,2;
```

- Almost all "minimum position" (about 71 a day): `fixed_amount` stack (explanation 2). Confirm with one v1 paper entry: a value
  of about Rs 40,000 is `fixed_amount`; about Rs 99,000 is `risk_based`.
- About 69 "only the 2 strongest" plus the 2 approved ones missing from the record: explanation 4 (M08 dropped them).
- Also compare `brain_finished_blocked`, `brain_finished_research_only` in the brain compare report (see section 5).

## 1. The path of one Brain TRADE idea (file:line, reason codes)

Order: M07 (`module.py:158-195`) builds the account (`account_snapshot`, `module.py:86-109`) and calls
`allocate` (`allocator.py:93`), which asks v1's `check_entry` per stock (`_v1_check`, `module.py:112-133`, strategy `None`, stop
= price minus 4%, `STOP_PCT` `module.py:30`). Then M08 reads the verdict (`rules.py:65-71`). Then the brain strategy turns it into a signal
(`strategies/brain.py:116-161`), and in practice stage v1's `check_entry` runs once more for the brain strategy
(`execution.py:1434-1452`).

| # | Rule that can refuse | Where | Code returned |
|---|---|---|---|
| 0 | Replay of a past date never approves | `module.py:160-171` | `REPLAY` |
| 0 | No price / stale data / not in instrument list | `module.py:52-73`, `module.py:114-117` | `NO_PRICE`, `DATA`, `NO_INSTRUMENT` |
| 1 | NO NEW TRADES banner | `allocator.py:115-119` | `MARKET` |
| 2 | DEFENSIVE: only the 2 strongest ideas a run | `allocator.py:130-139`, const `module.py:35` | `DEFENSIVE_LIMIT` |
| 3 | No free slot (held + already approved in run) | `allocator.py:140-150` | `POSITION_LIMIT` |
| 4 | v1 `check_entry`: entries halted | `risk.py:620-623` | `HALTED` |
| 5 | already holds it / stopped out recently / avoid list | `risk.py:632-647` | `ALREADY_OPEN`, `COOLDOWN`, `AVOID` |
| 6 | account-wide slots full | `risk.py:649-655` | `POSITION_LIMIT` |
| 7 | 15% drawdown from peak | `risk.py:683-692` | `DRAWDOWN` |
| 8 | share price above the small-account cap | `risk.py:694-701` | `SHARE_PRICE` |
| 9 | cap tier / small-company budget | `risk.py:712-732` | `CAP_TIER` |
| 10 | sector room below the minimum position | `risk.py:744-769` | `SECTOR_CAP` |
| 11 | liquidity (2% of 20-day traded value) | `risk.py:772-787` | `LIQUIDITY` |
| 12 | market-conditions room (deployable ceiling minus invested) below the minimum | `risk.py:790-809` | `DEPLOYABLE` |
| 13 | cash minus cash floor below the minimum | `risk.py:811-822` | `CASH_FLOOR` |
| 14 | size = smallest of risk-per-trade, single-stock cap, cash, sector, liquidity, market room, cash floor; below minimum | `risk.py:448-523`, `825-838` | `SECTOR_CAP`, `DEPLOYABLE`, `CASH_FLOOR`, `CASH`, `MIN_POSITION` (from `_CEILING_RULES`, `risk.py:45-52`) |
| 15 | cost incl. charges above cash | `risk.py:840-847` | `CASH` |
| 16 | M07 batch tally: one stock per sector (small accounts) | `allocator.py:168-178` | `SECTOR_CAP` |
| 17 | shrink to sector room, then to market room | `allocator.py:179-182` | `SECTOR_CAP`, `DEPLOYABLE` (shrinks; refuses only below minimum) |
| 18 | **DEFENSIVE halving, then minimum position** | `allocator.py:183-201`, const `module.py:34` | `DEFENSIVE_SIZE` (or the shrink rule that bound, else `MIN_POSITION`) |
| 19 | M08 turns a refused TRADE into WATCH "Good idea, but the risk check said no: ..." | `rules.py:65-71` | text only |
| 20 | Practice record: `to_signal` records it as BUY tagged `BRAIN_RISK_CHECK` | `strategies/brain.py:92-102,147-161` | `blocked_by_risk_limit` |
| 21 | Layer 2, practice scan: v1 `check_entry` with the brain strategy: share of slots, tv22 reserved room (`risk.py:372-395`) | `risk.py:657-679`, `execution.py:1434-1452`, `engine.py:76-96` | `POSITION_LIMIT`, `DEPLOYABLE`, ...; tagged blocked (`execution.py:1132-1140`); ranked out `SLOTS` (`execution.py:1263`) |
| 22 | Of the ideas that pass: only ONE a day is counted | `execution.py:1171-1190` | `ONE_PER_DAY` / `ALREADY_COUNTED` (`beyond_reserved_slot`) |

The ladder numbers (single-stock cap, minimum position, cash floor, slots) are `limits.py:127-229`. The ceiling by market
(20/30/55/75/85%) is `deployable.py` `BANDS`.

## 2. Simulation (real functions, fictional inputs)

Grid: accounts Rs 1L, 3L, 5L, 9.73L, 20L; banner NORMAL / DEFENSIVE; v1 regime normal (55%) / "caution" = weak (30%); books
0/5/7 open with 0 / 18.5 / 35 / 40 / 50% invested; share price Rs 150 / 800 / 2,500 (stop -4%, target +8%); idea's sector empty or already 20% of the
account. 540 scenarios per sizing mode. Full grid: `--csv`.

One idea, base book (5 open, 18.5% invested, Rs 800 share, sector free). Cell: pass amount, or the refusing rule and by how much it misses the minimum position.

`risk_based` (the code default):

| Account | NORMAL / normal | NORMAL / caution | DEFENSIVE / normal | DEFENSIVE / caution |
|---|---|---|---|---|
| Rs 1L | POSITION_LIMIT | POSITION_LIMIT | POSITION_LIMIT | POSITION_LIMIT |
| Rs 3L | pass 52,800 | pass 34,400 | DEFENSIVE_SIZE (miss 528) | DEFENSIVE_SIZE (miss 10,128) |
| Rs 5L | pass 72,000 | pass 56,800 | pass 36,000 | DEFENSIVE_SIZE (miss 4,474) |
| Rs 9.73L | pass 98,400 | pass 98,400 | **pass 48,800** | pass 48,800 |
| Rs 20L | pass 1,69,600 | pass 1,69,600 | pass 84,800 | pass 84,800 |

`fixed_amount`:

| Account | NORMAL / normal | NORMAL / caution | DEFENSIVE / normal | DEFENSIVE / caution |
|---|---|---|---|---|
| Rs 1L | POSITION_LIMIT | POSITION_LIMIT | POSITION_LIMIT | POSITION_LIMIT |
| Rs 3L | pass 27,200 | pass 27,200 | DEFENSIVE_SIZE (miss 13,328) | DEFENSIVE_SIZE (miss 13,328) |
| Rs 5L | pass 32,800 | pass 32,800 | DEFENSIVE_SIZE (miss 16,474) | DEFENSIVE_SIZE (miss 16,474) |
| Rs 9.73L | pass 40,000 | pass 40,000 | **DEFENSIVE_SIZE (miss 19,703)** | DEFENSIVE_SIZE (miss 19,703) |
| Rs 20L | pass 55,200 | pass 55,200 | DEFENSIVE_SIZE (miss 27,929) | DEFENSIVE_SIZE (miss 27,929) |

Pass rate over the whole grid (540 scenarios per mode; the other refusals are mostly slots and the sector/deployable rooms):

| Account | `risk_based` NORMAL | `risk_based` DEFENSIVE | `fixed_amount` NORMAL | `fixed_amount` DEFENSIVE |
|---|---|---|---|---|
| Rs 9.73L | 36 of 54 | 18 of 54 | 36 of 54 | **0 of 54** |
| Rs 20L | 36 of 54 | 24 of 54 | 36 of 54 | **0 of 54** |
| Rs 3L | 15 of 54 | 0 of 54 | 15 of 54 | 0 of 54 |

Smallest account for a DEFENSIVE idea (empty book, regime normal), `risk_based`: about **Rs 3.1 lakh** for a cheap share (Rs 50: 3.10L; Rs 150: 3.12L),
rising with the share price because whole shares are rounded down twice (once to the cap, once after halving): Rs 800: about 3.2 to 3.4L; Rs 2,500: about 4.1L.
DEV-02's "about 3.08 lakh" is therefore right for cheap shares and a little low for expensive ones. `fixed_amount`: **never**.
Room needed at Rs 9.73L under `risk_based`: a DEFENSIVE idea passes only while about Rs 80,000 of room is left under the
deployable ceiling (NORMAL needs about Rs 40,000), so invested must stay under Rs 4.55 lakh at the 55% ceiling, Rs 2.12 lakh at
30%, Rs 1.15 lakh at 20% (stressed). Those match DEV-02's arithmetic.

### The 8 Dec production replica (71 TRADE ideas, one run, 5 open, Rs 1,79,546 invested, regime normal)

| Sizing | Banner | Approved by M07 | Refused by rule |
|---|---|---|---|
| `risk_based` | DEFENSIVE | **2** (both also pass layer 2, the brain-strategy check) | `DEFENSIVE_LIMIT` 69 |
| `risk_based` | NORMAL | 3 | `POSITION_LIMIT` 68 (3 free slots) |
| `fixed_amount` | DEFENSIVE | **0** | `DEFENSIVE_SIZE` 71 |
| `fixed_amount` | NORMAL | 3 | `POSITION_LIMIT` 68 |

Deployable ceiling sensitivity (`risk_based`, DEFENSIVE): 55% or 75% approves 2; 30% approves 1; 20% (stressed) approves 0 (`DEPLOYABLE`).
The production reading is "normal" (55%), so the market-conditions limit is not binding today (room 3,55,636).

### Binding constraint at the production numbers (risk_based, one idea, Rs 800 share)

Smallest of: single-stock cap Rs 99,037 (10.18%), risk-per-trade Rs 2,43,264 (1% / 4% = 25%), sector room Rs 2,43,264, market room Rs 3,55,636,
cash above floor Rs 6,96,783. The **single-stock cap binds** (Rs 99,037); halved it is Rs 49,519, above the Rs 39,703 minimum. So:
**under `risk_based` nothing in sizing refuses an idea today; under `fixed_amount` the stack of "size at the minimum, then halve" does.**

### Do two caution rules stack?

Yes, in three places:
1. **v1's floor-sized order x the Brain's DEFENSIVE halving** (`risk.py:477-482` x `allocator.py:183-201`): fatal in `fixed_amount`.
   The halving exists because the minimum position is a floor on the value, and `fixed_amount` puts the position exactly on
   that floor. This looks unintended: `risk.py:469-476` was written to stop "fixed size below the floor" from refusing everything, and the DEFENSIVE
   halving re-creates the same failure one layer up.
2. **DEFENSIVE halving x the deployable fraction**: the halving is applied after the market-room shrink (`allocator.py:182-185`), so
   in a DEFENSIVE day the market-conditions limit is effectively half of itself again. A DEFENSIVE idea needs twice the minimum in room.
   At 55% that is harmless (Rs 80,000 of Rs 3,55,636); at 30% (weak) it needs invested below 21.8%; at 20% below 11.8%.
3. **tv22 reserved room**: on a non-NORMAL day v1 holds back `(min + price) / 0.5` for the brain (`risk.py:296-309`), which is
   consistent with M07's own rule (a test pins the two factors). It never blocked an idea in the replica.

## 3. Rule interactions that matter for the decision

- **The 2-idea cap is spent before M08 filters.** M07 sees all ~71 liked stocks (`module.py:38-83`), ranks by strength, approves 2.
  M08 later may wait one or both (`rules.py:89-155`). The cap is not refilled. This means even under `risk_based` the
  expected number of counted ideas in DEFENSIVE can be 0 on any day the top-2 by strength are not ideas M08 keeps.
- **The practice record is one idea a day at most** (`execution.py:1171-1190`, owner decision 25 Oct, "C"): a passing idea beyond the first of the
  day is tagged `beyond_reserved_slot` and does not count (`compare.py:35`), and a stock already counted and unfinished does not count again.
- **`_buy_slot_budget` is not the problem**: practice ideas never "fill", so slots are not used up (`engine.py:262-268`); it only bites when
  there is room for 0 (`execution.py:1263` tags them `SLOTS`).
- **The two slot formulas differ by one**: `engine.py:91` divides by `active_strategy_count`, `risk.py:669` by `active_strategy_count + 1`.
  Not binding with 8 slots; noted for review only.

## 4. What would have to be true for one idea to pass (production numbers)

All of these at once:
1. The banner is NORMAL, **or** it is DEFENSIVE and sizing is `risk_based` (not `fixed_amount`).
2. The idea is among the 2 strongest of the run (DEFENSIVE) or the 3 free slots (NORMAL).
3. Room: DEFENSIVE needs about Rs 80,000 of the deployable ceiling still free (today Rs 3,55,636, fine), NORMAL about Rs 40,000.
4. The stock is not already held (`ALREADY_OPEN`), not stopped out recently, not on the avoid list, its sector under 25%, cash above the floor, the account under the 15% drawdown.
5. M08's later gates keep it as TRADE.
6. To count toward the 30: it is the first passing idea that day, its decision is a validated recommendation (#697, `compare.py:276-279`), and it then finishes (target, stop, or 15 trading days).

## 5. What the gate counts

- `NEEDED_FINISHED = 30` (`compare.py:25`). `finished_brain_ideas` = finished placeable ideas, plus finished blocked ones only if
  `COUNT_BLOCKED_TOWARD_GATE` is True (`compare.py:322-325`). It is **False** (`compare.py:31`).
- Each counted idea must be eligible (`_finished_brain`, `compare.py:286-298`): a validated recommendation, else it is `brain_finished_research_only`
  (`ELIGIBILITY_NOTE` "0 eligible: no validated model for this plan"). This applies to blocked ones too.
- One idea per stock per day (`one_per_day`, `compare.py:63-69`), and at most one counted slot a day.
- Moving beyond practice also needs the trial gate to say "pass" (`stage.py:120-127`, `stage.py:223-231`), a second condition.
- **Blocked ideas are still scored.** `to_signal` records them as BUY with stop and target (`brain.py:147-161`), the scorer takes every signal with a stop,
  target and horizon (`predict.py:357-366`). They are reported as `brain_finished_blocked` (`compare.py:312-314`, `report`
  `compare.py:342`). So with 100% blocked, evidence exists today as research evidence: 252 recorded ideas since 4 Dec, of which only those already past
  target or stop (or horizon, about 25 Dec for 4 Dec ideas) are finished. Read `brain_finished_blocked` and `brain_finished_research_only` to see how many.
- Time, even if everything passed: at most 1 counted idea a day means 30 counted ideas need at least 30 trading days (about 6 weeks), plus up to 15 trading days for the last one to finish.

## 6. Options for the owner (nothing implemented; each sizing option needs owner approval + `review-risk`)

Simulated on the DEFENSIVE half of the `risk_based` grid (270 scenarios) and on the 71-idea replica. "Worst stop loss" is the biggest one-position loss at the -4% stop as a share of the Rs 9.73L account (for scale, a NORMAL-size position at the 10.18% cap loses 0.41%).

| Option | Touches sizing? | Grid pass (DEFENSIVE, `risk_based`) | Prod replica | Worst stop loss | Risk |
|---|---|---|---|---|---|
| A. Leave as is (caution by design) | no | 54 of 270 | 2 approved (`risk_based`), 0 (`fixed_amount`) | 0.20% | The Brain cannot produce counted evidence while the banner is DEFENSIVE; the M18 gate stalls for the whole defensive spell |
| B. Confirm and fix the stack: do not apply the DEFENSIVE halving on top of a `fixed_amount` order that is already at the minimum | **yes** | not simulated separately; `fixed_amount` is 0 of 270 today | 2 approved (the 2-idea cap then binds) | 0.20% to 0.41% | Smallest change that removes the "never passes" case; needs a test |
| C. "Halve, but never below the minimum position" | **yes** | 110 of 270 | 2 | 0.20% (positions are between half and the minimum, never larger than M07's own approved size) | Risk only goes down versus full size; DEFENSIVE positions are not as small as the halving intends |
| D. Softer halving x0.75 | **yes** | 93 of 270 | 2 | 0.31% | A weaker "caution" signal in a defensive market |
| E. DEFENSIVE minimum position at 50% of normal | **yes** | 108 of 270 | 2 | 0.20% | Smaller positions where fixed charges weigh more (`risk.py:834-838` reason) |
| F. Raise the 2-idea cap (3 to 5) | **yes** (`module.py:35`) | n/a (count rule) | cap 3 gives 3 approved; cap 5 is limited by the 3 free slots | 0.20% each | More DEFENSIVE trades; helps only if M08 keeps them |
| G. Count blocked-but-scored ideas as research evidence for the gate: `COUNT_BLOCKED_TOWARD_GATE = True` | no sizing; changes what the 30 means (`compare.py:31`) | n/a | all 252 recorded ideas become evidence once finished and eligible | none | Counts ideas that nothing could have bought, so it proves the idea quality, not the limits; needs a clear owner decision and the owner's wording on the Brain screen |
| H. Fix M07/M08 order: apply M08's gates (sector, playbook, uptrend) before M07 spends its 2 approvals, or refill the cap | no sizing; touches brain order | n/a | up to 2 ideas that M08 keeps | none | Needs a brain change and a test; do the SQL in the section above first to see whether it is the cause |
| I. Report-only: when a DEFENSIVE idea is refused for size, say how much room it needs ("needs Rs 80,000; Rs 60,000 left") and store the rule in the Signal (today only `BRAIN_RISK_CHECK`) | no | n/a | n/a | none | Cheapest; stops "why no trades" being a mystery |

Suggested order, for the owner to decide: first run the read-only query and confirm the sizing mode (no change needed); if the cause is
the `fixed_amount` stack, option B (or C) is the smallest rule change and removes a failure that no one intended; do I (reporting) either way; G is a separate
decision about what counts as evidence and does not need a sizing change. Account size for the 100-user paper trial (M1/M3): DEV-02's testing note stands, with
about Rs 3.4 lakh as the lower end for any DEFENSIVE day under `risk_based` and no size at all under `fixed_amount`.

## Limits of this analysis

- Production data, the prod `.env` and the nightly brain run were not read; the sizing mode in prod is inferred from project memory and the open-position
  size, and must be confirmed. The 252 / 69 / 71 counts and the 8 Dec account figures are as supplied.
- The simulation fakes only reads (holdings, slot count, regime fraction, drawdown, halts, cool-downs, traded value). The real rule code, ladder, sizing and allocator run unchanged.
- Costs and slippage in `buy_cost` are the real ones; liquidity is assumed fine; one idea at a time unless stated.
- M08's later gates and the owner's top-5-sector setting were not simulated (they read stored brain facts).
