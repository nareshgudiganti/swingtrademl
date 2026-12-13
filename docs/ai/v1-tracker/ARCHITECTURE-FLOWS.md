# TradeMind — architecture and flow baseline (11 Dec 2026)

This is a partial source map, not a completed architecture audit. The existing [target architecture](../../architecture/TARGET-ARCHITECTURE-PROPOSAL.md) and [roadmap](../../ROADMAP.md) remain authoritative. Keep the modular monolith; no new runtime platform. File paths below were fetched from main on 11 Dec unless marked candidate. Full call chains, exact model artifacts, route consumers and runtime state remain to be reconciled against a pinned checkout.

## Logical layers
| Layer | Purpose | Confirmed source anchors |
|---|---|---|
| L1 | Data foundation | `backend/src/swing_trade_ml/services/identity/__init__.py` (resolve), `db/models/identity.py` under same backend package (Security, SecuritySymbol, SecurityAlias, ScoreLedger) |
| L2 | Processing/scanning | `workers/jobs.py` (job_daily_ingest, run_daily_scan), `services/engine.py` (eligible_instruments, run_all_active) |
| L3 | ML | `ml/features.py` (build_features, latest_feature_row); `ml/train.py` (walk_forward, train_model); `ml/predict.py` (predict_instrument, predict_watchlist); `ml/registry.py` (artifact lifecycle) |
| L4 | Brain | `brain/module.py` (ModuleRegistry, BrainModule), `brain/modules/__init__.py`, `brain/runner.py` (execute) |
| L5 | Services/evidence | identity service, ScoreLedger, engine; other report/portfolio contracts require local tracing |
| L6 | API/access | `api/v1/router.py`, `core/modules.py`; capability registry merged via #800 |
| L7 | Presentation | `frontend/src/App.tsx`; exact TradeMind route/component/hook mapping remains to be checked |
| LX | Operations | `workers/scheduler.py`, `workers/jobs.py`, `core/modules.py`; #875 merged |

Paths without prefix refer to `backend/src/swing_trade_ml/`. An existing function or module import proves presence, not active runtime behavior.

## Application registry (confirmed `core/modules.py`)
6 core: core.auth, core.safety, core.orders, core.health, core.admin, core.portfolio.
8 optional: finance (parked), mutual_funds, brain, discover, today, watchlist, reports, research_lanes.
All 14 are declarations, not 14 completed product features. Core order/paper-mode safeguards remain protected; no real-money execution.

## Brain registry (confirmed explicit imports in `brain/modules/__init__.py`)
| ID | Package |
|---|---|
| M01 | m01_quality |
| M02 | m02_perception |
| M03 | m03_state |
| M04 | m04_situations |
| M05 | m05_memory |
| M06 | m06_reason |
| M07 | m07_risk |
| M08 | m08_decide |
| M09 | m09_learn |
| M10 | m10_market |
| M11 | m11_sector |
| M12 | m12_stock |
| M13 | m13_news |
| M14 | m14_portfolio |
| M15 | m15_tracker |
15 explicitly imported modules. Earlier M00–M17/M01–M18 references in requirements/architecture are not proof of extra installed modules. Reconcile orchestrator stages versus installed modules locally. Runtime modes and completion not verified.

## Flows (conceptual, with source anchors)
```mermaid
flowchart TD
  A[Data and identity] --> B[Processing and scanning]
  B --> C[Feature and research score records]
  C --> D[Brain assessment]
  D --> E[Stored evidence]
  E --> F[Application services and APIs]
  F --> G[Presentation]
  E --> H[Isolated research observation]
  H --> I[Evaluation and diagnostics]
  J[Security and operational safeguards] -.-> F
  J -.-> B
```
Do not interpret the diagram as the exact scheduler or call graph. Legacy scan, separate scoring, research and Brain paths may differ. No automatic activation or feedback changes.

| Flow | Map to actual code/evidence | Remaining verification |
|---|---|---|
| F01 data/scanning | workers/jobs.py; services/engine.py | job order, inputs, output tables, freshness and failure handling |
| F02 ML lifecycle | ml/features.py; ml/train.py; ml/predict.py; ml/registry.py | model IDs/versions, algorithm actually selected, full feature list, serving consistency |
| F03 Brain/evidence | brain/module.py; brain/runner.py; registered modules | runtime modes, orchestration, stored decisions and provenance |
| F04 screen/API | api/v1/router.py; frontend/src/App.tsx; #933/#935 held | exact backend reader and screen contracts |
| F05 identity | services/identity; db/models/identity.py | rename history and consistent score readers |
| F06 research | roadmap M5, #284, #924/#928/#929 | trace isolated synthetic fixtures and learning evidence |
| F07 access | core/modules.py; api/v1/router.py; #800/#789/#906/#911 | role/entitlement acceptance evidence |
| F08 jobs/alerts | workers/scheduler.py, workers/jobs.py; #925 held | scheduled chain evidence and failure states |
| F09 recovery | #875 merged; #926 held; E8 | owner-sanitized recovery evidence |
| F10 admin | core/modules.py, #789/#885 | verify actual view and capability states |

Training source imports GradientBoostingClassifier, RandomForestClassifier, LogisticRegression and StandardScaler; that is evidence of available code, not the algorithm or parameters of a particular registered artifact. No model validation claimed.

## Known audit gaps
- Resolve the exact main/RC SHA, actual deployment, tests/reviews and acceptance evidence.
- Local-only DEV-QUEUE.md/HANDOFF.md must never be published; use sanitized summaries only.
- Old master roadmap path is absent on main; canonical docs/ROADMAP.md replaces it.
- Reconcile all mandatory V1 scope, including M5 research verdict versus engineering-only acceptance and M6 exclusion, with owner.
- Map remaining issues to unique functional tasks; validate dependency edges, duplicate work, exact source paths and screen calls. Keep parked scope and frozen policies unchanged.
