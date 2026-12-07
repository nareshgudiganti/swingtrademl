# Stock daily intelligence (#390 S2)

Plain English: every day, for every followed stock and each of the 5, 10 and 15 session horizons, the system must
either hold one observation that can be found again, or say why it has none. Nothing here is a new table. It connects
what already exists. Code: `services/identity/daily.py` (read-only); tests: `backend/tests/test_s2_daily_intelligence.py`.

## 1. Who is "covered"
A **covered stock** is a *followed* stock: an active equity instrument with `is_watchlisted = true`
(`scan_rank_writer._followed`, the same list `horizon_nightly` uses), tied to a permanent `security_id`
(S1: `resolve(token=...)`). `identity.universe.all_security_ids` lists every stock that exists and is **not** the
covered set. Reuse the followed list; do not invent another.

## 2. What every covered stock has, per session and horizon
Exactly one of these states (existing words only; `daily.daily_coverage` reports them):

| State | Meaning | Where it is written |
|---|---|---|
| scored | a horizon record with a score and a decision | `horizon_records` (and `score_ledger` `scored` when the research switch is on) |
| stale | newest daily bar is older than the session | no-data record (5-day job), ledger `stale`/`missing` row, `scan_runs.stale_count` |
| missing | fresh bar, no score, or no model for the horizon | NO_DECISION record, ledger `missing` row, `scan_runs.missing_count` |
| unresolved | no stock identity yet | `scan_runs.skipped_symbols` |

Evidence for a score has its own four words (`brain/score_evidence.HORIZON_STATUSES`): **missing / unvalidated /
insufficient / available**. They describe the quality of the proof, never the score. A missing score is never 0, and
evidence of one horizon is never used for another.

## 3. Field to authoritative source
| Observation field | Authoritative table.column |
|---|---|
| stock | `horizon_records.security_id` / `score_ledger.security_id` (permanent); Brain tables: `consumers.security_for_horizon_decision` (symbol on the run's day) |
| session | `horizon_records.session_date`, `score_ledger.session_date`; Brain: `daily.decision_session(run)` = session before the run's entry session (the Brain's own outcome rule) |
| scan key / scan | `horizon_records.scan_key`, `score_ledger.scan_key`, `scan_runs` (unique: scan_key + horizon + pass); `daily.scan_key(h, session)` |
| horizon | `horizon_records.horizon_days`, `score_ledger.horizon_days`, `brain_horizon_decisions.horizon_days` (5, 10, 15; part of every key) |
| model id / name / version | `horizon_records.model_id/model_name/model_version`, `score_ledger.model_*`, `brain_horizon_decisions.model_*` (plain copies) |
| prediction definition | `ml_models.label_kind/target_return_pct/stop_return_pct`; `horizon_records.policy_code/target_pct/stop_pct`; `brain_horizon_decisions.label_kind/model_target_pct/...` |
| model score | `predictions.probability` and `prediction_revisions` (revision); `horizon_records.score`; `score_ledger.score` |
| Brain assessment | `brain_horizon_decisions` (`state`, `word`, `score` only if the Brain gave one) |
| evidence provenance / recipe | `score_ledger.recipe_id/recipe`; `prediction_revisions.recipe_id`; `brain_horizon_decisions.score_evidence` (trace) |
| data timestamp | `horizon_records.input_cutoff`, `score_ledger.input_cutoff`, `predictions.ts` |
| validation status | `score_evidence.horizon_evidence(...)["status"]` (not stored per row today) |
| revision | `horizon_records.revision/supersedes_id`, `score_ledger.revision/supersedes_id`, `prediction_revisions.revision` |

## 4. Rules the code keeps
- Exact retry adds nothing; a changed value is the next revision; the old revision is never edited.
- `daily.link_horizon_decision` ties a Brain assessment to its stock, session, scan and the ledger and record rows of
  the **same stock, session and horizon**. A word without a score stays without one; no other horizon stands in.
- `daily.check_position_provenance` answers agree / disagree / unknown for a position's `signal_id` and
  `brain_decision_id`. A mismatch or a dangling id is never accepted.
- Writers stay behind their own switches, all off by default: `HORIZON_NIGHTLY_ENABLED`,
  `HORIZON10_NIGHTLY_ENABLED`, `HORIZON15_NIGHTLY_ENABLED`, `SCAN_RANK_WRITER_ENABLED`, `BRAIN_MULTI_HORIZON`.
  With the research switches off the 10 and 15-day ledger step is skipped (records are still written when the job runs).

## 5. Known gaps (no migration written)
- The Brain's score-source session is not stored on `brain_horizon_decisions`; the session is derived (section 3).
- Validation status is computed from the evidence file, not stored per daily row. Storing it would need a column.
- Brain-run ledger rows (`source = brain`) take the run's IST date as session and the score's horizon, so they may
  differ by a session from `decision_session` for a run made before the open.
