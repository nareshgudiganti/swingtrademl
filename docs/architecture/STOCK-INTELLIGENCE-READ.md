# Stock intelligence read contract (#390 S4)

One read, two shapes, no new storage. `services/stock_intelligence.py` gathers what the app already records about a
stock and labels where each piece came from. It writes nothing, scores nothing and ranks nothing.

## Endpoints (read only, `api/v1/endpoints/ml.py`)

| Route | Use | Limits |
|---|---|---|
| `GET /ml/stock-intelligence/{security_id}` | one stock, each horizon (5, 10, 15) on its own line | `days` 1-120 sessions (default 30) or `since`/`until` spanning at most 120 sessions; `limit` 1-120 items per list (newest first, `truncated` says when more exist); `horizon` repeatable |
| `GET /ml/stock-intelligence` | many stocks, the LATEST answer per horizon (Daily Scan, Discover) | `limit` 1-200, `offset`; filters `horizon`, `session`, `state` (lifecycle); a fixed number of SQL statements; looks at 2000 stocks at most (`universe_capped`) |

Who may call: the route is not in `core/plans.py` `ROUTE_RULES`, so today only the owner (or the API key) is let in;
everyone else gets 403, no credentials 401. The service also protects itself: `include_research` is true only for the
owner. Without it 10D and 15D, any `research_only` row, every Brain assessment and the Brain case-memory count are not
returned, and asking for a research horizon is a 403. A decision word, reason and plan are shown to a non-owner only when
that model is on the owner-approved validated list (`core/research_config.py`, empty today). Every item carries
`actionable` and a plain-English `label`. `actionable` is true only for a 5-day, non-research TRADE record that is not
expired and whose model is on that list. Past-test results on file (`evidence_status`) decide nothing.

## The facts on every score: contract version 1 (V3-E-05)

Every record, ledger score and Brain assessment carries `score_facts`, built by `services/score_contract.py`:

| Field | Meaning |
|---|---|
| `contract_version` | 1. New fields are added beside the old ones; removing or changing one needs version 2, and version 1 keeps working until every screen has moved |
| `model_id`, `horizon_days`, `score_date` | As stored with the score |
| `source` | `horizon_record`, `score_ledger:<its source>` or `brain_horizon_decision` |
| `freshness` | `state` (`current`, `older`, `expired` = older than its own horizon, `unknown`) and `age_sessions` |
| `validation_status` | `validated` or `not_validated`, with `validation_reason_code` and `validation_reason` |
| `unknown` | The names of facts that are not recorded. They are sent as null, and the score is `not_validated` |

`validated` needs an entry in the list for exactly this model, version, horizon, target, stop and policy, a stored plan
that is that approved policy in full (its half-out rule too), and the model's own score (a Brain row of the ledger, a
combined score or an unfamiliar source is not). A ledger score has no plan beside
it, so it is judged on its horizon's approved rule. A view of a past time never uses today's list (`NOT_AS_OF`).

## Where each category comes from

| Category | Store | Read through |
|---|---|---|
| Identity (id, symbol on the last closed session, name, status) | `securities`, `security_symbols` | `identity/intelligence_reads.refs_for` |
| Freshness (latest bar date and close, stale or not) | `candles` (daily), via the stock's `instruments` rows | `stock_intelligence._freshness` |
| Latest observation per horizon (decision, score, model, policy, revision, research_only, scan key, input cutoff) | `horizon_records` | `horizon_records.latest_per_horizon`, `records_for` |
| Evidence status (missing, insufficient, unvalidated, available) | registered model + evidence file, computed | `brain/score_evidence.horizon_evidence` |
| Lifecycle state and derived outcome of a record | candles + trading calendar, computed | `research_lifecycle.lifecycles_for_rows` |
| History of model scores | `score_ledger` (each source kept apart) | `ledger.history`, `ledger.latest_per_horizon` |
| Brain assessments and their graded outcomes (owner only) | `brain_horizon_decisions`, `brain_horizon_outcomes` | `identity/intelligence_reads.brain_assessments` |
| Case memory (owner only; a count, not the cases) | `brain_horizon_experience` | `identity/intelligence_reads.experience_counts` |

## Rules

- A horizon never borrows another horizon's row, score, evidence or Brain assessment: no record means `no_record`.
- Horizon records, the score ledger and the Brain are three sources; none is merged into one number. Classic bot
  signals and strategies are not part of this read.
- A Brain assessment is the row's own score; a missing score stays missing.
- Score sources: the owner reads every ledger source. Anyone else reads only `v1_scan`, `tracker`, `catch_up`
  and `backfill`, in the one-stock read and the collection alike (Brain scores stay owner-only).
- Market mode, sector and the context run: anyone but the owner is answered from paper-book runs only.
- Missing prices, a stale bar, an old record (`latest_is_latest_session` false) and a missing model are explicit.
- All switches off still works: the endpoints answer with explicit missing states.

## Limitations (also returned in every answer)

- Validation status is computed on read from the validated-model list, not stored.
- No outcome is stored for research records; the lifecycle result is derived from candles. Brain outcomes are the stored
  `brain_horizon_outcomes` rows.
- The Brain's session date is derived from its run time by its own entry rule.
- Score ledger rows with no horizon are left out.
