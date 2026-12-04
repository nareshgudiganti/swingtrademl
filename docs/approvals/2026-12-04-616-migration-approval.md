# #616 approval request: score recipe columns, prediction revision log, frozen evaluated predictions

Date: 2026-12-04 (IST). Status: REQUEST FOR MIGRATION APPROVAL. Nothing is applied anywhere except throwaway local test databases.
Design (owner approved 4 Dec 2026, D1, D2 Option R, D2b, D6): `docs/superpowers/specs/2026-12-04-616-one-scoring-path-design.md`, section 5 (PR #663).
Checked against `origin/main` `6a09c2c7`.

## What this is, in plain English

Today a score can be recomputed for the same day and silently replace the stored one, and a stored score does not say
which settings produced it. This migration adds only what is needed to fix that:

1. Two empty, optional columns on the score ledger (`recipe_id`, `recipe`) to record the settings a score was made with.
   Old rows stay empty, which reads "recipe not recorded".
2. One new add-only table, `prediction_revisions`: every different score of the same day's bar is kept, never edited.
3. A database guard on `predictions`: once a prediction has its outcome, its score (probability, class, price,
   features) can no longer be changed. The outcome columns can still be written.

No existing row is changed. No backfill.

**What changes on deploy (no switch, as approved in design row 7):** the live watchlist scan (`job_predict_watchlist` and the ML predict endpoint that calls `predict_watchlist_fresh`) uses the new writer from the first run after deploy. Plainly:

- A re-score of a bar that already has a row seeds revision 1 from the old row and appends revision 2 when the value differs; an identical re-score writes nothing.
- A row that already has an outcome (`evaluated_at` set) is never refreshed; the later score is only logged as a revision.
- The live path passes `recipe=None`, so new revisions have a NULL `recipe_id` until rows 9-11 (after 29 Jan 2027).
- The old `_upsert_prediction` (still used by `predict_watchlist`) raises through the new trigger only when it re-scores a bar that already has an outcome, which is close to unreachable.
- Nothing else reads the new columns or table until later rows of #616.

## Verified facts

- Alembic head is `growwfills01` on `origin/main` `6a09c2c7`. New revision `scorerecipe01`, `down_revision` `growwfills01`.
  Open PR #661 adds `braindecevid01` on `growwfills01`: **whichever PR merges second must re-parent its migration onto the other** (agreed; the parent is not changed now).
- Not a hypertable; no change to `candles`.
- Frozen trial files and `ml/predict.py` are untouched.

## Schema

```sql
ALTER TABLE score_ledger ADD COLUMN recipe_id VARCHAR(32);   -- NULL = recipe not recorded
ALTER TABLE score_ledger ADD COLUMN recipe JSONB;
CREATE INDEX ix_score_ledger_recipe_id ON score_ledger (recipe_id);

CREATE TABLE prediction_revisions (
    id BIGSERIAL PRIMARY KEY,
    model_id INTEGER NOT NULL REFERENCES ml_models (id) ON DELETE RESTRICT,
    instrument_id INTEGER NOT NULL REFERENCES instruments (id) ON DELETE RESTRICT,
    ts TIMESTAMPTZ NOT NULL, revision INTEGER NOT NULL,
    predicted_class INTEGER NOT NULL, probability DOUBLE PRECISION NOT NULL,
    price_at_prediction DOUBLE PRECISION NOT NULL, features JSON, label_kind VARCHAR(16),
    recipe_id VARCHAR(32), recipe JSONB,
    scored_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    supersedes_id BIGINT REFERENCES prediction_revisions (id) ON DELETE RESTRICT,
    bar_final BOOLEAN,
    horizon_days SMALLINT NOT NULL,  -- copied from ml_models.prediction_horizon_days at write time
    CONSTRAINT ck_prediction_revisions_revision CHECK (revision >= 1),
    CONSTRAINT ck_prediction_revisions_horizon_days CHECK (horizon_days >= 1));
CREATE UNIQUE INDEX uq_prediction_revisions_key ON prediction_revisions (model_id, instrument_id, ts, revision);
-- BEFORE UPDATE / DELETE (row) and TRUNCATE (statement) triggers raise "append-only"

-- trigger on predictions: BEFORE UPDATE, raises when OLD.evaluated_at IS NOT NULL and any of
-- probability, predicted_class, price_at_prediction, features (as text) changes
```

Downgrade drops the triggers, both functions, the table, the index and the two columns.

## Things to know before approving

- Horizon: a revision stores its own `horizon_days` (from the model at write time), because `ml_models.prediction_horizon_days` is mutable and defaults to 15, and revisions written with `recipe=None` carry no recipe horizon. The CHECK is only `>= 1`, not `IN (5, 10, 15)`, because the model column is free-form (set by API payload) and existing models were not verified against that set.
- The scan now processes stocks in instrument id order so concurrent batches take row locks in one fixed order.
- `ml_models` deletes: the new table uses RESTRICT (a model with logged revisions can no longer be deleted), unlike `predictions` (CASCADE).
- The old `predict._upsert_prediction` (still used by `predict_watchlist` until 29 Jan) would now raise on the rare case it re-scores a bar that already has an outcome, instead of overwriting it. The watchlist scan in `watchlist_prediction.py` uses the new writer and never raises for this.

## Validation

Local throwaway databases only: from-empty `alembic upgrade head`, `scripts/check_migrations.py`, `downgrade -1`, `upgrade head`, check again; plus private-schema trigger tests. Results are in the PR.

## Later gates, each asked separately

Merge of the migration PR (a merge does not deploy), the deploy that runs `alembic upgrade head`, rows 6 and 8 that start reading the new columns.
