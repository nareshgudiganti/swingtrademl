# V2-M01-T05 reuse map: data quality diagnostics

- Task: V2-M01-T05 (P0, code, reuse). Requirement: reuse the freshness and coverage services; expose missing, stale and
  conflicting data in educational research views; map readiness, freshness and missing-score explanations before adding
  UI; do not duplicate existing data-quality services. Acceptance: fixtures show explicit unavailable states; no change to
  decisions; **a reuse map and tests for explicit missing and stale reasons** (this page is the reuse map).
- Base: origin/main `71269ab4`; written 22 Dec 2026 (IST) by DEV-01. Docs only: no code, no test run (test counts come from
  reading the files), no production read. Line numbers are at the base SHA.
- Built under this task: PR #1076 (slice 1, `a65a6dca`) and PR #1087 (slice 2, `2ad3b6a3`), both merged and in production
  `96dfca22`. Both are **owner only** (owner decision D1, 21 Dec 2026).

## 1. The map: each need, what answers it, what pins it

"Existing" means the service was there before T05 and T05 calls it; "T05" means the slice added it.

| Need | Answered by (service, `file:line`) | Pinned by (test) | What T05 added |
|---|---|---|---|
| **Readiness**: is today's scan session ready to run, which stocks are missing its bar | `services/scan_readiness.py:36` `Readiness`, `:61` `target_session`, `:103` `check` (status waiting, partial, complete; required, arrived, missing counts) | `test_scan_readiness.py` (12 tests) | Nothing new. Not shown on the stock profile: it is a whole-scan fact, shown to the owner on Admin and in the ops digest |
| **Freshness of a stock's price**: is the newest bar the one expected | `core/bar_freshness.py:36` `BarStatus`, `:54` `expected_session`, `:84` `bar_problems`; per-stock `services/data_quality_breakdown.py:124` `breakdown_for_bars`, `:202` `breakdown_at` (the FRESHNESS part) | `test_bar_freshness.py` (19 tests), `test_data_quality_breakdown.py` (24 tests) | Nothing new. The profile already showed the freshness part of the 5-part breakdown (`stock_data_checks.py:30` `_quality`) |
| **Freshness of each data source** (price, delivery, deals, FII/DII, restrictions, events), each judged at its own publication time | `services/source_freshness.py:135` `classify_dated`, `:350` `evaluate`, `:386` `checks` (states ok, ok_quiet, expected_lag, stale, incomplete, unavailable, `:44-52`) | `test_source_freshness.py` (20 tests) | Nothing new. Shown on Admin > Models (`pages/AdminScoringData.tsx`, `/ops/data-freshness`, `api/v1/endpoints/ops.py:49`) |
| **Coverage**: how many of the stocks meant to be scored were scored, per model | `services/scoring_coverage.py:97` `build`, `:183` `check` | `test_scoring_coverage.py` (11 tests) | Nothing new. Shown on Admin > Models (`/ops/scoring-coverage`, `ops.py:60`) |
| **Price-data quality, in named parts** (freshness, completeness, plausibility, consistency, corporate-action integrity) | `services/data_quality_breakdown.py:49` `COMPONENT_NAMES`, `:72` `Component`, `:82` `QualityBreakdown`; on the profile through `services/stock_data_checks.py:30` `_quality` and `:164` `checks_for` | `test_data_quality_breakdown.py` (24), `stockDataChecks.test.tsx` ("all five named parts", "names a failing part", "unavailable: no data is Not available") | Nothing new (#771). Members already get the named parts through `stock_data_checks.py:129` `member_view` (D16), unchanged by T05 |
| **Would the brain consider this stock** (and the plain reason if not) | `services/universe_eligibility.py` (#770): `Reason` and `REASON_TEXT` (`:40-60`), `stock_eligibility`; on the profile through `stock_data_checks.py:41` `_eligibility` | `test_universe_eligibility.py` (20 tests), `test_universe_eligibility_equals_brain.py` | Nothing new |
| **Missing-score reason**: why a stock has no 5-day score | `services/no_score_reason.py:20-61` (codes and `REASON_TEXT`), `:87` `bar_facts`, `:120` `code_from_bars`, `:139` `for_decisions`; already used for brain idea cards (`api/v1/endpoints/brain.py:113-133`, `beginner_views.py`) | `test_no_score_reason.py` (7), `test_brain_no_score_reason.py` (5) | **Slice 1:** `stock_data_checks.py:82` `score_gap_for` calls `bar_facts` + `code_from_bars` as of the profile's own session, with `model_active=None` (never claims "no active model" for a past session); named only when stored bars prove it (no bar, too little history), else `unknown` ("No score today. The reason was not recorded."); a stale newest bar is an `observed` note, never the cause. Wired at `services/stock_intelligence.py:500-506`, only when the 5-day line was asked for and has no score |
| **Explicit unavailable state** for a part that cannot be read | Each part is `None` and the screen says "Not available", never a guess and never "fine" (`stock_data_checks.py:1-9`, `:164-186`; `StockDataChecks.tsx:216`) | `test_stock_score_gap.py:67`, `test_stock_corrections.py:116` (a failed read is None and the profile survives); `stockDataChecks.test.tsx` ("Not available." for a part the server could not read; "a read that failed says not available") | Both new parts follow the same rule |
| **Price corrections**: a stored bar changed after we stored it (the one honest "conflict" with a single price source) | Table `candle_corrections` (service-1 gap #13, `ingestion._upsert_candles`); admin read `services/admin_candle_log.py:56` `correction_row`, `:196` `build_candle_log`; arrival timing `:128` | `test_admin_candle_log.py` (10 tests) | **Slice 2:** `admin_candle_log.py:77` `stock_corrections` (two statements; bounds in SQL: known-at `corrected_at <= request time`, event date = last 20 trading sessions up to the profile's session on the shared trading clock; true count plus the 3 newest) and `stock_data_checks.py:103` `corrections_for` (states `changed`, `none_on_record`, or None); the admin row builder is shared, not copied (`test_stock_corrections.py:154`) |
| **Where it is shown** | `frontend/src/trademind/StockDataChecks.tsx` (`:75` `SplitNoteLine`, `:110` `CorrectionsLine`, `:153` `ProfileStates`, `:216` `StockDataChecks`) inside the stock profile panel; types in `frontend/src/api/stockIntelligence.ts` | `stockDataChecks.test.tsx` (30 cases) | **Slices 1 and 2:** the no-score reason line (owner only) and `CorrectionsLine` ("Price for 20 Nov was changed after we stored it: close 100.00 to 101.50 (+1.5%), recorded 21 Nov"; "No changed prices on record for the last 20 sessions") |

## 2. Rules the two slices keep (and where they are tested)

| Rule | Evidence |
|---|---|
| Owner only; members' fields unchanged | `test_stock_score_gap.py:108,130` and `test_stock_corrections.py:129,139` (a member token gets neither, over HTTP); `stockDataChecks.test.tsx` ("a member profile never renders it") |
| The brain never calls the display-only code | `test_stock_score_gap.py:102`, `test_stock_corrections.py:148` |
| No look-ahead | Slice 1: bars up to the end of the profile's session only (`test_stock_score_gap.py:80`). Slice 2: known-at (`test_stock_corrections.py:64`) and event date (`:74`) |
| Trading clock, IST | the 20-session window counts across a holiday (`test_stock_corrections.py:80`); times shown in India time (`:51`) |
| No cost growth | query count does not depend on the number of changes (`test_stock_corrections.py:165`) |
| Words, not verdicts | "has no verdict, colour or advice words" (`stockDataChecks.test.tsx`) |
| No score, decision, threshold or trading rule changed; no route, migration or capability | both PRs; reuse only |

## 3. What is not covered (so acceptance is made knowingly)

1. **Members.** They see the older named quality parts, the one-word eligibility result with its plain reason when a rule fails, and the split note (D16, `stock_data_checks.py:129`), and nothing from T05: no
   no-score reason, no corrections line. A member version would be a new slice and an owner decision.
2. **Conflicting data between sources.** There is one price source (Kite), so there is nothing to conflict. The quality
   breakdown says so itself, as two "not measured" entries, `source_confidence` and `cross_source_agreement`
   (`data_quality_breakdown.py:51-59` (`NOT_MEASURED`)). What T05 shows is a later change to our own stored price. Reconciling two sources is
   V2-M01-T09, which waits on V2-M07-T01.
3. **Follow-up O-m1.** A stock with 252-271 bars shows "unknown" instead of "too little history": the true warm-up is about
   272 bars, but `no_score_reason.MODEL_WARMUP_BARS = 252` (`no_score_reason.py:52`). The fix is in the shared reason code that
   brain idea cards also use, so it changes more than this screen and needs its own review.
4. **Readiness and per-source freshness are not on the stock profile.** They are whole-system facts, already on Admin and in
   the ops digest; T05 added nothing to them (the requirement says reuse, not duplicate).
5. **The VIX freshness fix** (owner decision 22 Dec, frozen module) is tracked under this task but is separate frozen-chain
   work after the re-baseline; it is not part of this acceptance.
6. **Not measured here:** any production count (how many stocks show each reason, how many corrections exist). No test was
   run for this page.

## 4. Reading of the acceptance criteria

| Criterion | Status |
|---|---|
| Fixtures show explicit unavailable states | Met: `test_stock_score_gap.py` (11 tests) and `test_stock_corrections.py` (13), plus `stockDataChecks.test.tsx` |
| No change to decisions | Met: no decision, score or threshold code touched; the brain never imports the display code (two tests) |
| Reuse map | **This page** (every need mapped to an existing function, its test and what T05 added) |
| Tests for explicit missing and stale reasons | Met: missing (no bar, too little history, unknown, not recorded), stale (observed note, never a cause) and corrections, each with a test above |

Acceptance can be recorded as "accepted, owner-only scope, items 1-3 and 5 stay as recorded follow-ups".
