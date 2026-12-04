# #261 design: record every Brain check behind a decision (4 Dec 2026, IST)

Issue: #261 (parent Feature 4, #229). Requirements: `docs/requirements/feature-4-brain-decisions-explanations.md` (AC-21 to AC-24,
owner decisions D2 to D5, section 11). Baseline: `origin/main` `cbfa4eab`. Inputs: verification notes #275 (PR #632), #276 (PR #631),
#277 (PR #633), #278 (PR #634).

**Design only.** The owner approved the design on 4 Dec 2026 (D5) and deferred implementation that touches decision files and
database migrations. Nothing here is built. Each slice in section 12 names the approval it needs.

## Plain-English summary

Today a stored Brain decision keeps its word and the reasons up to the step that stopped it. It does not say which checks passed,
which were missing, which model scored it, which horizon the score was for, or which policy numbers were in force. This design adds
that record to the existing decision row, once, at the moment the decision is stored, and the database refuses to change it later.
Members never see it; the owner sees counts and per-stock detail. Old decisions stay as they are and show "Not recorded".

## 1. What is recorded

Per decision (idea or holding), written once by `brain/service.py` `_store` in the same insert as the decision:

| Field | Type | Source today | Notes |
|---|---|---|---|
| `checks` | JSONB list | built from `BrainContext` (section 2) | the per-check record |
| `primary_reason_code` | varchar(40) | the rule that set the final word | e.g. `risk_check`, `DATA_NOT_CHECKED` |
| `secondary_reason_codes` | JSONB list | every other cause that fired | includes causes no more cautious than the final word (#277 limit) |
| `model_id`, `model_name`, `model_version` | int, varchar(64), varchar(64) | `data_manifest["score_model"]` (`score_evidence.scoring_model_record`) or M06's combiner version when `score_source = "combined"` | NULL when no score |
| `prediction_horizon_days` | smallint | the opinion's own `horizon_days` (`fallbacks.py` `_score_horizon`) | separate from `horizon_days` (plan, stays 15 by decision A6) |
| `input_cutoff` | timestamptz | the newest bar the score used (`Snapshot.as_of` / M01 `last_bar_date`) | IST date rule applies on display |
| `evidence_version` | smallint | constant in the builder | lets readers know the record's shape |

Per run, in `brain_runs.context` (no new column):

- `data_manifest.policy` (built in S1, PR #641; stored inside the existing data manifest, where every reader of run
  provenance already looks): `{"version": <sha256[:16] of the decision numbers>, "values": {...}}`. Values: every
  `DecidePolicy` field (`m08_decide/policy.py:13-39`) including `disabled`, plus `BRAIN_SECTOR_GATE_TOP_N` and the playbook
  gate setting. Written by `brain/data_manifest.py` (not a decision file); a failure stores None and never fails a run.
  The M07 limit ladder is not included: limits scale with account size and live in `services/limits.py`; adding them
  is a later choice, not needed to close Feature 4.
- `check_counts`: `{check: {PASS: n, BLOCK: n, UNAVAILABLE: n, SKIPPED: n}}`, computed once at store time for the admin screens.

## 2. The checks and their states

States: **PASS** (the check ran and allowed the idea), **BLOCK** (it ran and lowered the word), **UNAVAILABLE** (it should have run
but had no answer: module failed, timed out, fallback answered, input missing), **SKIPPED** (switched off by the owner, in shadow, or
disabled by the policy).

One check record:

```json
{"check": "data_freshness", "required": true, "state": "BLOCK", "module": "M01", "mode": "on",
 "reason_code": "DATA_STALE", "reason": "Last price is from 21 Sep; expected 3 Dec.", "inputs_as_of": "2026-09-21"}
```

| Check | Module | Required (D2) | PASS / BLOCK source | UNAVAILABLE when |
|---|---|---|---|---|
| `data_quality` | M01 | yes | `DataQuality.score >= 0.6` and no NaN/zero close | no record for the stock (`DATA_NOT_CHECKED`, `constitution.py:81-83`) |
| `data_freshness` | M01 | yes | `behind == 0` against the expected bar (`quality.py:43-50,123`) | as above |
| `market_state` | M10 / M03 | yes | banner NORMAL = PASS; DEFENSIVE = PASS with note; NO_NEW_TRADES = BLOCK | M10 absent and fallback answered (`fallbacks.py:86-118`) |
| `model_opinion` | M06 or fallback | yes | liked = PASS; below buy level = BLOCK (`weak_signals`) | no score for the stock |
| `prediction_identity` | run manifest | yes | model id and version known | `score_model` is None (unreadable model file) |
| `risk_gate` | M07 | yes | verdict approved = PASS; refusal = BLOCK with M07 rule code | no verdict (`NO_RISK_GATE` / `NOT_APPROVED`) |
| `decision_rules` | M08 | yes | final word | M08 absent and the decide fallback answered |
| `sector` | M11 | only while the sector gate is on | `sector_gate` rule | no sector rank |
| `setups` | M12 | only while the playbook gate is on | `playbook_gate` rule | no candles / under 60 bars |
| `similar_cases` | M05 | no | `negative_expected_result` rule | under 30 cases (recorded as UNAVAILABLE with the count, fixing the #276 wording gap) |
| `news_events` | M13 | no, but a known event window is AVOID | `event_window` rule | no event feed |

Rules for the state (all only toward caution, D3):

- A **required** check that is UNAVAILABLE gives no new paper entry for that stock: the word is at most WATCH and the primary reason
  names the missing check (AC-23). M07's "no quality record is fine" (`m07_risk/module.py:63`) is already caught by the constitution;
  the recorder makes it visible, it does not add a second gate.
- An **optional** check that is UNAVAILABLE or SKIPPED never blocks. Its absence is recorded and explained in plain words.
- A check that the active policy switches on (sector gate, playbook gate) is required while it is on. The builder reads this from
  the run's `policy` values, so the record says why it was required.
- Holdings: the same shape, with `risk_gate` and `model_opinion` usually SKIPPED (holding rules do not use them).

## 3. Reason codes

- Codes already exist and are reused, not invented: M08 rule ids (`rules.py:131-155`, `220-231`), M07 refusal rule names (`POSITION_LIMIT`,
  `DATA`, `NO_PRICE`, `MARKET`, `LIQUIDITY`, ...), constitution reasons (`NO_RISK_GATE`, `DATA_NOT_CHECKED`, `NOT_APPROVED`).
- `primary_reason_code` = the code of the rule whose reason is `reasons[0]`.
- `secondary_reason_codes` = every other rule that fired, in rule order. To get the ones `downgrade` ignores (no more cautious than
  the current word, `contracts.py:304-305`), the engine collects each rule's proposal before applying it. **The words do not change**:
  the collection is read-only and the caution grid (`test_brain_caution_only.py`) plus a stored-run replay comparison prove it.
- Later benefit (not in scope): `what_would_change`, `public_verdict` and the strategy tag match reason **text** today (#277
  architectural challenge). They can move to codes once codes are stored.

## 4. Prediction identity and model version

- No new identity scheme. The decision row id plus `run_id` is the decision identity; model identity is copied onto the row from the
  run's `score_model` record (since #377) so a WAIT or AVOID also carries it (#276 defect 1).
- `score_ledger` (write-once, `db/models/identity.py`) is the shared prediction store. `append_from_brain_run` leaves
  `model_name`, `model_version` and `horizon_days` empty today because the decision did not know them (`ledger.py`). With the new
  columns it fills them, and `run_ref` stays the run id. It is called from the admin CLI only today; slice S7 calls it after each live
  nightly store (idempotent: a repeat is a no-op).
- Feature 1 (#616) plans an input-recipe tag on every stored score. When it lands, the builder adds `input_recipe` to the identity.
  Coordinate with the Feature 1 session; do not add a recipe field before #616 defines it.

## 5. Immutability

`brain_decisions` rows are updated later on purpose (outcome fields by M09, overrule fields by the owner), so the row cannot be
append-only. The evidence fields can:

- A `BEFORE UPDATE` trigger refuses any change to `checks`, `primary_reason_code`, `secondary_reason_codes`, the model fields,
  `prediction_horizon_days`, `input_cutoff` and `evidence_version` once they are non-NULL. Same pattern as
  `score_ledger_append_only()` (`alembic/versions/20261123_1200_identity_phase1.py:25-139`).
- `brain_runs.context["policy"]` and `["check_counts"]` are written in the same transaction as the decisions. A later code path that
  rewrites `context` must keep these keys (test).

## 6. Idempotency and retries

- One run id, one store: `_store` runs in one transaction; a failure rolls back the decisions and the evidence together.
- A queued run that fails and is re-requested gets a new run id. A superseded earlier live run keeps its evidence for history
  (`_supersede_earlier`, `service.py:332`).
- The builder is pure: same `BrainContext` in, same evidence out (unit test). The ledger append is a no-op on repeat.
- Replays (`live = False`) record evidence too, so a replay can be compared check by check with the live run of that date.
- From #278 (PR #634): `brain_decisions` has no unique key on `(run_id, symbol, kind)`; idempotency relies on each run id being new.
  The S2 migration adds that unique key. A failed run stores status and error only, no stage trace (`service.py:201-211`), and a retry
  is a new run id with no link back. S3 also writes the run trace on failure and records `retry_of` (the failed run id) in
  `brain_runs.request`, so a retry shows which stages ran before.
- M09 grading is already idempotent (`outcome IS NULL` filter, `scoring.py:62-80`) and never grades replays or superseded runs. It
  grades every idea on the 15-day plan (+8% / -4% / 15 bars, `scoring.py:104`), which matches decision A6. A 5-day outcome for a Brain
  idea exists nowhere: the #263 ledger reads only the h05 lane. A read-only link from a decision to the h05 ledger rows (by the
  prediction identity in section 4) is a later, separate item.

## 7. Storage growth and retention

Estimate (not measured; the universe size on production was not read in this session):

- One check record is about 120 bytes of JSON; 11 checks are about 1.3 KB per idea decision before PostgreSQL compression.
- Nightly run: N ideas. For N = 100 to 300, about 130 to 400 KB per run.
- Intraday runs every 15 minutes are holdings only (`workers/job_runs.py:60`). Recording only `primary_reason_code`,
  `secondary_reason_codes` and the non-PASS checks for holdings keeps this to a few KB per run.
- Total: roughly 0.2 to 0.6 MB per trading day, 50 to 150 MB per year before compression.

The droplet ran out of disk on 22 Nov, so: no deletion is proposed now (old runs are already kept forever and nothing prunes them),
but the daily Brain check reports the size of `brain_decisions` and warns above 1 GB. A retention rule for intraday and `why` runs is
an owner decision when that warning first fires.

## 8. API performance and batch writes

- Writes: the evidence goes into the same `brain_decisions` insert, so no extra round trips. Counts are computed once per run.
- Reads: list endpoints (`/brain/runs/latest`, Today, Discover, the ideas table) never load the JSONB (deferred column load). Only
  the Observatory per-stock detail and an owner-only per-decision endpoint read it.
- Admin counts read `brain_runs.context["check_counts"]`, not `jsonb_array_elements` over every decision.

## 9. Access

- Owner-only (D4): `checks`, reason codes, model fields, `check_counts` and `policy`. Served by the Observatory (`require_owner`) and
  the daily Brain check.
- Members get the plain first reason only. `_decision_out` (`api/v1/endpoints/brain.py`) strips the new fields for non-owners, and the
  route walk in `test_brain_member_owner_routes.py` covers the new endpoint.

## 10. Migration and rollback

- One Alembic migration: nullable columns on `brain_decisions` (section 1) plus the trigger. No backfill: rows stored before it stay
  NULL and the stock page keeps saying "Not recorded" for them.
- Order: migration first (the release runs Alembic), then code that writes the fields behind `BRAIN_DECISION_EVIDENCE` (default off),
  then the owner switches it on.
- Rollback: switch the setting off (writes stop; columns stay harmless). A full downgrade drops the trigger and the columns and loses
  the recorded evidence; take a `pg_dump` of `brain_decisions` first.

## 11. Approvals and boundaries

- Decision files touched (owner approval each, listed in `backend/tests/trial_freeze.json`): `brain/service.py` (`_store`),
  `m08_decide/engine.py` (collecting secondary causes, read-only), possibly `brain/contracts.py` (Decision fields).
- Migration: owner approval.
- No change to words, sizes, levels, stops, limits, models or module modes. The h05 lane's pinned `ml/` files are not touched.
- Feature 2's B6 (decision id / prediction id) is the same work as S2: build it once.

## 12. Build slices

| # | Slice | Files | Needs | Proves |
|---|---|---|---|---|
| S1 | Pure evidence builder `brain/evidence.py` (context → checks, codes, counts) and the run `policy` record | new file; `brain/data_manifest.py` | nothing (not decision files) | unit tests per check and state; same context, same output |
| S2 | Migration: decision columns + immutability trigger | `alembic/versions/`, `db/models/brain.py` | owner approval (migration) | migration up/down on the test DB; trigger refuses an update |
| S3 | `_store` writes the evidence behind `BRAIN_DECISION_EVIDENCE` | `brain/service.py` | owner approval (decision file) | AC-21, AC-22; stored-run replay gives identical words |
| S4 | Secondary causes collected in the engine | `m08_decide/engine.py` | owner approval (decision file) | AC-16 unchanged; caution grid unchanged |
| S5 | Admin counts on the daily Brain check and Observatory detail | `services/brain_daily_check.py`, `brain_observatory.py`, Observatory page | after S3 | AC-24; member route test |
| S6 | Stock page steps read the record instead of "Not recorded" | `frontend/src/trademind/brainSteps.ts` | after S3 | AC-14 with recorded steps |
| S7 | Ledger filled from the decision's model fields, after each live nightly store | `services/identity/ledger.py`, the nightly job | after S3 | ledger rows carry model and horizon |

S1 can start now. S2 to S4 wait for the owner's approval.
