# TradeMind application architecture — V1 foundation and V2 evolution

**16 Dec 2026 | Repository-source map and proposed target architecture**  
Status: planning documentation, not a production verification or complete code audit. V1 RC `bb62bb55`; latest main observed `27e010b1`; last reported production `a4536ef3`. V2 adds to the same modular application. The authoritative roadmap, `CLAUDE.md` and `AGENTS.md` prevail. This document does not authorize changes to production, research, financial execution or protected code.

## 1. Architecture at a glance

```mermaid
flowchart TB
  U["L7 • React / Vite • Existing screens"]
  A["L6 • FastAPI • Authentication • Capabilities"]
  S["L5 • Application services • Stock identity • Evidence readers • Reports"]
  C["L4 • Central Brain • DatedReader • Runner • Stored evidence"]
  M["L3 • ML features • Registry • Historical outputs"]
  P["L2 • Worker / APScheduler • Ingest • Processing"]
  D["L1 • PostgreSQL / TimescaleDB • Redis • Source metadata"]
  X["LX • Job health • Access tests • Audit • Backup / restore • Release gates"]
  U --> A --> S
  S --> C
  P --> D
  D --> M
  D --> C
  M --> C
  C --> S
  X -.-> A
  X -.-> P
  X -.-> D
  classDef base fill:#E0F2EE,stroke:#087F80,color:#123D46
  classDef ops fill:#E7EEF8,stroke:#254A78,color:#152F52
  class U,A,S,C,M,P,D base
  class X ops
```

Arrows show logical interactions, not an exact call graph or a schedule. The stored evidence path is the shared interface for presentation. There is no proposed second Brain, new decision engine, event bus, vector database or microservice platform.

## 2. Deployment and data ownership

```mermaid
flowchart LR
  Browser["Browser • React frontend"] --> API["FastAPI API process"]
  API --> PG[("PostgreSQL / TimescaleDB")]
  API --> R[("Redis")]
  W["Worker process • APScheduler"] --> PG
  W --> R
  W --> Art["Versioned model artifacts"]
  S["Existing market/reference sources"] --> W
  PG --> B["Backup and recovery evidence"]
  CI["GitHub PR / CI / independent review"] -.-> Gate["Manual owner-approved release"]
  Gate -.-> API
  Gate -.-> W
```

The Docker compose file declares frontend, api, worker, postgres and redis, plus backup/report helper services. This is a modular monolith with separately running API and worker processes, not a collection of separately deployed business microservices. Runtime process health, active switches and exact running revision are not established by file presence.

| Logical owner | Source anchors | Responsibility |
|---|---|---|
| Identity | `services/identity/`, `db/models/identity.py` | Stable security identity, dated symbol resolution, score ledger |
| Market/reference data | `services/ingestion.py`, `market_feeds.py`, `source_freshness.py` | Source metadata and dated data availability |
| Job orchestration | `workers/scheduler.py`, `jobs.py`, `services/run_health.py` | Scheduling, status and failure evidence |
| ML | `ml/features.py`, `train.py`, `registry.py`, `model_card.py` | Model/feature metadata and historical evaluation evidence |
| Brain | `brain/reader.py`, `runner.py`, `service.py`, `modules/__init__.py` | Central orchestration, dated reads, persisted assessments |
| Read services | `services/stock_intelligence.py`, `score_history.py`, `score_consistency.py`, `idea_report.py` | Authorized, consistent historical evidence |
| API / permission | `api/v1/router.py`, `core/modules.py`, `services/capabilities.py`, `holding_privacy.py` | Backend authorization and module boundaries |
| UI | `frontend/src/App.tsx`, `trademind/TradeMindApp.tsx`, `trademind/pages/` | Rendering, navigation, status and source-backed context |
| Operations | `services/ops_digest.py`, `backup_freshness.py`, `support_bundle.py` | Reliability, recovery, sanitized diagnostics |

Backend paths above are relative to `backend/src/swing_trade_ml/`; frontend paths are relative to repository root. Directory and selected file inspections support presence, not complete behavior.

## 3. Central Brain and evidence boundary

```mermaid
flowchart TD
  H["Historical inputs and existing records"] --> DR["DatedReader • as-of boundary"]
  DR --> Core["M00 • orchestration / runner"]
  Core --> Mods["M01–M15 • explicitly imported modules"]
  Mods --> Store["brain/service.py • persisted run and evidence"]
  Store --> Ledger["Score ledger / run history"]
  Store --> Readers["Authorized evidence readers"]
  Ledger --> Readers
  Readers --> UI["Existing screens"]
  Readers -.-> Q["V2 • educational Q&A with citations"]
  Store --> Lab["Isolated research observatory / historical diagnostics"]
  Lab -.-> Review["Human-reviewed research observations only"]
  classDef planned fill:#F2EAFE,stroke:#7955B5,stroke-dasharray:5 4,color:#382265
  class Q planned
```

| Module | Verified explicit import |
|---|---|
| M01 | Quality |
| M02 | Perception |
| M03 | State |
| M04 | Situations |
| M05 | Memory |
| M06 | Reason |
| M07 | Risk |
| M08 | Decide |
| M09 | Learn |
| M10 | Market |
| M11 | Sector |
| M12 | Stock |
| M13 | News |
| M14 | Portfolio |
| M15 | Tracker |

M00 is orchestration, not an additional explicit import. Historical design references M16 alerts, M17 console and M18 lifecycle controls; do not count these as imported modules or claim active stages from documentation. Research remains isolated; no automated feedback changes, model activation or financial transactions. The V2 assistant consumes only authorized educational/historical evidence, cites sources, reports uncertainty and does not generate independent financial decisions.

## 4. V2 target architecture — additions on existing layers

```mermaid
flowchart TB
  subgraph V1["Existing reusable V1 foundation"]
    V7["L7 • Existing UI"]
    V6["L6 • Existing API & permissions"]
    V5["L5 • Shared read services"]
    V4["L4 • Central Brain and stored evidence"]
    V3["L3 • ML registry and historical records"]
    V2["L2 • Worker and scheduler"]
    V1D["L1 • Identity, PostgreSQL, Redis, source metadata"]
    V7 --> V6 --> V5 --> V4
    V1D --> V2
    V1D --> V3
    V3 --> V4
  end
  subgraph P["V2 proposed extensions • not shipped"]
    UI["Research UI / diagnostics / assistant"]
    E["Authorized evidence contract / retrieval"]
    ML["ML observability and reproducibility"]
    R["Historical validation and research journal"]
    D["Provenance, calendar, completeness and history"]
    O["Reliability, privacy, retention, cost and support"]
    X["Provider / licensing assessment"]
  end
  V7 -.-> UI
  V5 -.-> E
  V3 -.-> ML
  V4 -.-> R
  V1D -.-> D
  V2 -.-> O
  X -.-> D
  E -.-> UI
  R -.-> UI
  ML -.-> UI
  classDef planned fill:#F1EAFE,stroke:#7955B5,stroke-dasharray:5 4,color:#382265
  class UI,E,ML,R,D,O,X planned
```

| Layer | V2 work | Milestones |
|---|---|---|
| L1 Data | Dated provenance, historical coverage, source reconciliation assessment, schema debt audit | M01, M07, M08 |
| L2 Processing | Scan history, calendar, recovery, immutable evidence design | M01, M08 |
| L3 ML | Model cards, lineage, historical diagnostics, reproducibility, drift visibility | M03, M05 |
| L4 Brain | Evidence reuse, comparison, timeline, learning observations | M02, M04, M05 |
| L5 Services | Read-only context and evidence, source-attributed profiles | M02, M04, M06, M07 |
| L6 API/access | Shared role/capability enforcement, privacy, isolation and retention | M00, M02, M04, M06, M08 |
| L7 UI | Research overview, assistant, historical validation and notifications | M04, M05, M06 |
| LX Operations | CI, recovery, cost, support, technical debt, architecture audit | M00, M08, M09 |

All entries are proposals, including when an existing partial implementation is likely reusable. Audit before writing code. External sources remain assessment/design/synthetic fixtures only. Existing company filings and event data are first assessed for reuse.

## 5. Main data and interface contracts

```mermaid
flowchart LR
  ID["Security identity • dated symbol mapping"] --> R["Authorized read context"]
  SRC["Source metadata • event and known-at timestamps"] --> R
  RUN["Stored run • version / as-of"] --> R
  EV["Stored evidence • source refs / limitations"] --> R
  AUTH["Role / capability / book access"] --> R
  R --> VIEW["UI and educational research assistant"]
  R --> AUDIT["Sanitized trace and diagnostics"]
```

These are conceptual contracts, not a new schema or new endpoint commitment. Existing models include identity, market, ML, brain, scan, horizon, capability, account/auth and research-related records. V2 must specify ownership, timestamps, access, retention, provenance, and compatibility in reviewed design before proposing a migration. No schema or frozen changes are authorized here.

## 6. Ten end-to-end flow maps

| Flow | Existing source anchors | V2 verification / extension |
|---|---|---|
| F01 Data and scan | workers/jobs, services/ingestion, scan_summary | Calendar, source readiness, history, recovery |
| F02 ML lifecycle | ml/registry, model_card, features | Reproducibility and historical diagnostics |
| F03 Brain/evidence | brain/reader, runner, service | Authorized evidence contract, provenance |
| F04 UI/API | App.tsx, api/v1/router, stock_intelligence | Consistent source-backed response and unavailable states |
| F05 Identity | services/identity, db/models/identity | Dated history consistency and lineage |
| F06 Research | brain_observatory, paper_observatory | Read-only historical validation and isolated synthetic tests |
| F07 Access | capabilities, holding_privacy, module registry | Role matrix, privacy, assistant isolation |
| F08 Jobs/alerts | scheduler, run_health, alert_settings | Restart/retry audit, notification diagnostics |
| F09 Recovery/release | backup_freshness, compose, CI | Recovery verification, compatibility and rollback evidence |
| F10 Admin/config | admin modules/capabilities/jobs endpoints | Health and read-only diagnostics |

## 7. Version and release architecture

```mermaid
flowchart LR
  A["V1 • 24/24 code rows evidenced"] --> B["V1 • pre-deploy decisions and checks"]
  B --> C["Authorized deployment and runtime verification"]
  C --> D["Final V1 acceptance pending"]
  E["V2 • 58 candidates / 10 milestones"] --> F["3 read-only audits ready"]
  F --> G["Scope and dependency approval"]
  G --> H["Approved isolated implementation and review"]
  H --> I["V2 integration and separate acceptance"]
  A -. "Reuse existing foundation" .-> E
  classDef pending fill:#FFF0D7,stroke:#CC8A25,color:#68400D
  classDef plan fill:#F1EAFE,stroke:#7955B5,color:#382265
  class B,C,D pending
  class E,F,G,H,I plan
```

V1 has 33 approved rows: 24 code rows with implementation/tests/review/merge evidence; eight of nine verification rows mapped and tested. Final production acceptance and exact running revision read-back remain pending. E8 backup/recovery evidenced; E7 old sign-off does not transfer to the new RC. V2 has 58 proposed candidates, 3 ready read-only audits, 55 blocked, zero confirmed complete, no approved overall percentage. Research verdicts are distinct from both software release tracks.

## 8. Security, quality and governance

- Server-side role, capability and book authorization on every evidence path. UI hiding is not access control.
- Keep user/private data outside assistant prompts unless explicitly approved under a reviewed privacy contract; prefer synthetic/public educational fixtures. Redact and minimize retained content.
- Review known-at/as-of and calendar constraints, missing-data states, immutable records and provenance; never silently fabricate evidence.
- Keep existing module boundaries, tests, audit evidence, CI and explicit head-specific owner merge approval. No direct main push, production access or deployment through this tracker.
- Frozen research, migration, external-provider and other sensitive changes retain their separate gates. No financial execution or model activation.
- Keep DevCenter a read-only visualization of approved evidence, not a second authority. Do not mix V1 and V2 task denominators.

## 9. Audit scope and source of truth

Sources inspected: [master roadmap](../../ROADMAP.md), [V1 tracker](../v1-tracker/tracker.json), [V1 architecture flows](../v1-tracker/ARCHITECTURE-FLOWS.md), [solution overview](../../architecture/TRADEMIND-SOLUTION-OVERVIEW.md), [architecture gap register](../../architecture/architecture-gaps.md), selected backend and frontend directories/files, and 100 returned open issue records. [V2 tracker](tracker.json) contains task IDs, dependencies, scope, layers and evidence gates. The architecture audit is incomplete: exact API call chains, actual deployed behavior, model artifact details and exhaustive issue coverage remain to be reconciled by the three kickoff audits.
