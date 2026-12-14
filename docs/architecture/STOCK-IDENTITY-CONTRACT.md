# Stock identity contract (#390 S1)

One permanent stock id (`securities.id`, called `security_id`) names a stock for good. Every other record keeps the
key it already has. This page says which key is the real one for each record, and how it reaches `security_id`.
Nothing new is stored: all of it is read through `services/identity` (`resolve`, `get_ref`, `consumers`).
A helper answers `None` when it is unsure. It never guesses and never writes.
Read API details: `IDENTITY-READ-API.md`. Tests: `backend/tests/test_s1_identity_contract.py` (S1) plus the
`test_identity_*.py` files.

| Record | Authoritative key | How it reaches `security_id` | Status |
|---|---|---|---|
| Permanent stock | `securities.id` (ISIN when known) | is the id | `test_identity_resolver.py` |
| Instrument | `instruments.id` (token + symbol; `security_id` column, filled by the admin backfill) | `consumers.security_for_instrument`: token and symbol must agree, and so must the stored column if set | S1 `test_instrument_*` |
| Symbol text on a date (watchlist, Brain tables, fills) | symbol + exchange + the row's own date | `consumers.security_for_symbol(on=date)`; old symbol works only for old dates | S1 `test_symbol_change_*`, `test_date_outside_*` |
| Broker token (incl. re-issued) | `security_aliases` (kite_token) | `resolve(token=)`; old and new token agree | S1 `test_reissued_token_*` |
| Daily scan | `scan_key` (`h5:2026-11-26`) + horizon + pass (`scan_runs`) | no stock of its own; it is the scan that scored the stock rows below | `test_horizon_records.py`; S2 `test_scan_runs_one_row_per_key_horizon_pass_*` |
| Model | `ml_models.id`; the record also copies name + version | plain copied ids, so a record outlives the model row | `test_score_history.py` |
| Prediction | `predictions` (model_id, instrument_id, ts) | `instrument_id` -> `security_for_instrument` | S1 `test_prediction_*` |
| Prediction revision | `prediction_revisions` (model_id, instrument_id, ts, revision) | same instrument path; exact retry adds nothing, a new value is the next revision | S1 `test_prediction_exact_retry_*` |
| Score ledger row | security_id + session + horizon + source + model name/version + revision | stored `security_id` | S1 `test_score_ledger_*`; `test_identity_s2_ledger.py` |
| Research record (horizon record) | `horizon_records` security_id + session + horizon + model_id + version + revision | stored `security_id` (`save_for_symbol` resolves the symbol on the record's session) | S1 `test_horizon_record_*`, FICTO test |
| Research signal | `signals.signal_key` (unique where set) -> `instrument_id` | instrument path | `consumers.security_for_signal_key` (the key's instrument must be the row's own); S2 `test_signal_key_resolves_*` |
| Research tracking / rank | `horizon_ranks.horizon_record_id` (+ rank_revision) | its record's `security_id` (also stored) | `test_horizon_records.py` (ranks not re-tested in S1) |
| Brain decision | `brain_decisions` (run_id, symbol) | `security_for_brain_symbol`: symbol on the run's IST day | S1 `test_brain_decision_and_outcome_*` |
| Brain horizon decision | `brain_horizon_decisions` (run_id, symbol, horizon) | `security_for_horizon_decision` | S1 same test |
| Historical outcome | `brain_horizon_outcomes.horizon_decision_id` (one per decision) | `security_for_horizon_outcome`: its decision's stock | S1 same test |
| Position | `positions.id` -> `instrument_id` | `consumers.security_for_position` | S1 `test_position_and_its_policy_*` |
| Position-policy provenance | `position_policies.position_id` (is the position id) with plain `signal_id`, `brain_run_id`, `brain_decision_id`, `model_id/name/version` | the position's stock; provenance ids are plain copies (not foreign keys) so they survive deletes | S1 same test; S2 `daily.check_position_provenance` checks `signal_id` (a signal) and `brain_decision_id` (a `brain_decisions` row, not the per-horizon table) belong to the position's stock: agree / disagree / unknown |

Horizons 5, 10 and 15 never share a key: `horizon_days` is part of every key above (S1 `test_the_three_horizons_never_share_a_key`).

## Rules
1. Ask "which stock is this?" only through `services/identity`. Do not match symbol text yourself.
2. Read a stored symbol as it was on the row's own day, never today.
3. Two identifiers that name different stocks give `None`.
4. A record is written once; a changed result is the next revision, an identical retry writes nothing.
5. Account rows (positions, tracking) are per account; identity answers "which stock", not "whose".

## Renames with a new Kite token (R02-T04 #960, #982)
- The owner joins them with `identity.admin link-rename --old OLD --new NEW --from DATE`. The OLD `instruments` row
  stays in v1 as it is (still active).
- Re-linking that leftover row (`backfill-instruments`, `backfill-scores`, the tracker's score history, a watchlist
  add, a ledger write: all go through `writer.ensure_for_instrument`) returns the same `security_id` and writes
  nothing: a symbol the stock has closed is not reopened while another of its own rows carries its open symbol.
- A rename back on the one token (A -> B -> A, same token) is followed by the nightly as usual.
- A rename back that involves the leftover row (back to OLD on its old token, or on a third token the sync moved onto
  the OLD row) is the owner's explicit step: `link-rename --old NEW --new OLD --from DATE`. Until then the nightly
  leaves it alone (the stock keeps NEW). Tests: `backend/tests/test_r02_t01_acceptance.py`.

## Known gaps (no migration proposed yet)
- `instruments.security_id` is only filled by `identity.admin` backfill; `ensure_for_instrument` leaves it empty, so
  resolution falls back to token + symbol. Minimum fix: have `ensure_for_instrument` set it (no schema change; needs owner review).
- `brain_decisions` / `brain_horizon_decisions` keep symbol text only. It resolves through symbol + run date, which is
  correct unless the symbol history is missing (then `None`). Adding a `security_id` column is NOT needed today.
- (closed in S2, read-only) `position_policies.signal_id` / `brain_decision_id` are cross-checked by `daily.check_position_provenance`; nothing calls it from trading code.
