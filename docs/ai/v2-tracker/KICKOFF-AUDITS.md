# TradeMind V2: kickoff audits (V2-M00-T01, T02, T03)

**17 Dec 2026 | Read-only audit of main `96278103` | Scope still Proposed**

These three read-only audits check every V2 candidate task in [tracker.json](tracker.json) against what is already on
`main`. The results are recorded per task in the `audit` field and summarised in `kickoff_audit`. Nothing here approves
scope, implementation, merges, migrations, frozen-file changes or deployment. V2 stays **Proposed** until the owner
approves scope (V2-M00-T04) and, separately, the Wave 1 kickoff. V1 release acceptance continues independently and
comes first.

## Result

- **58 tasks:** 21 reuse, 26 extend, 6 gap, 4 process, 1 deferred.
- **Depth:** the 44 original tasks got a file-level audit. The 14 tasks added in #1015's final commits got an existence check only. These are marked `*` below and need a file-level check when they start.
- **Genuinely new capability (gap):** the AI research assistant (V2-M04-T01..T05) and the outside data-provider decision (V2-M07-T01).
- **Mostly built already:** in most areas V2 means exposing, verifying and joining up existing services. Building new ones is the exception.

### Findings that remove work (marked resolved; do not schedule)

1. Data quality is already split into components and shown: `services/data_quality_breakdown.py`, `StockDataChecks.tsx`.
2. Bar arrival time already exists in `candle_arrivals.received_at`, and permanent scan history already exists in the `scan_runs` table (append-only, off by default). The only missing record is the 15:45 legacy scan.
3. ADR-002 to ADR-005 exist, and CI already runs a schema-drift check (`backend/scripts/check_alembic_drift.py`).
4. Model drift and parity already cover every active model (`model_drift.py`, `model_parity.py`).
5. One stock read contract (#390 `stock_intelligence.py`) and one cross-screen score consistency check (`score_consistency.py`) already exist.
6. A synthetic 100-account precedent (#796 `load_test_349.py`), notification diagnostics (#251), a sanitized support bundle (#376) and restore drills already exist.
7. V2-M03-T05 duplicates V2-M00-T02's deferred register. V2-M01-T01 duplicates #464.

### Findings that add or correct work

- **Privacy:** the observatory list endpoints are owner-only but do not filter by book (noted in the #1011 review). This is proposed under V2-M02-T04.
- **V2-M08-T02:** its anchor #335 is the wrong scope. The proposal is two follow-up issues for the #800 and #875 Minors, opened only on owner approval.
- **Missing issue links:**
  - #266 and #526 â†’ V2-M03-T03
  - #677, #379 and #796 â†’ V2-M05-T03
  - #333 and #311 â†’ V2-M07
  - #818 and #823 â†’ V2-M01-T02
- **Open issues with no V2 task, for the owner to decide:** #702, #703, #704 and #356.

## Isolation rules for every V2 task (V2-M00-T03)

1. **Read-only by default.** V2 code never imports `brokers`, `services/execution`, `services/engine` or the entry lock. Reads go through `DatedReader` or the observatory read-only session.
2. **Frozen files are read, not edited.** Do not edit any path in `backend/tests/trial_freeze.json` (98 paths) or the four files behind the h05 protocol hash without the owner's freeze approval. Put new reads in separate V2 services.
3. **Use the existing access rules.** Identity goes through `services/identity`. Access goes through `require_capability`. Books go through `can_read_book` / `readable_run`. Holdings go through `holding_privacy`. The seven-role probe (`backend/scripts/e6_role_check.py`) covers privacy.
4. **Default off.** New screens and endpoints sit behind a capability that is off by default.
5. **Owner gates.** Every migration needs its own owner approval. So does any outside provider, new secret or data leaving the server, which also needs `security-review`.
6. **Release boundary.** V2 never joins V1 RC `bb62bb55`. The owner chooses one of two rules: no V2 code on `main` until V1 is deployed and accepted, or only default-off V2 code before then.

## Deferred register (V2-M00-T02)

Every deferred V1 item keeps its existing issue and owner decision:

| Item | Issue / anchor | Gate |
|---|---|---|
| Corporate actions steps 1-4 | #464 | freeze approval per step (step 3 also needs a risk review) |
| Point-in-time eligibility wiring | #770 | freeze |
| Provenance columns | #536 item 3 | migration |
| Permanent scan history (15:45 legacy scan) | V1 owner decision "later" | owner; migration only if a new table is needed |
| D18 same-day rerun overwrite | V1 known limitation | freeze (`brain/service.py`) |
| obv_slope skew and finished-bar check | V1 deferred | freeze, after the h05 trial |
| Same-session fill and prediction overwrite | #354, #355 | freeze, after the h05 trial |
| 100-portfolio scale | V1 R06-T01, #677, #379 | owner decision; synthetic only |
| #800 and #875 Minors | V1 tracker follow-ups | none (Minor) |
| Five-day verdict | time-gated (late Jan 2027) | time |
| News, fundamentals and macro feeds | V2-M07-T01 | owner provider decision |

Board "Not now" tickets are excluded and are not referenced by any V2 task.

## Per-task results

`*` = existence check only.

### V2-M00: Architecture and foundation

| Task | Class | Already on main | Proposed change | Resolved (do not schedule) |
|---|---|---|---|---|
| V2-M00-T01 Audit current capability inventory | process | — | This audit. Map recorded in KICKOFF-AUDITS.md. | — |
| V2-M00-T02 Audit V1 deferred requirements | reuse | docs/ai/v1-tracker/tracker.json (deferred decisions); docs/ai/v1-tracker/RELEASE-TRACKER.md | Deduplicated deferred register recorded in KICKOFF-AUDITS.md; V2-M03-T05 folds into it. | Every deferred V1 item already has an owner decision; map, do not re-decide. |
| V2-M00-T03 Audit boundaries and V1 isolation | reuse | docs/decisions/ADR-001..ADR-005; brain/reader.py (DatedReader, frozen); core/capabilities.py, api/capability_gate.py; backend/tests/trial_freeze.json | Boundary map and isolation rules recorded in KICKOFF-AUDITS.md. | ADR-002..ADR-005 already exist; no new ADR needed for boundaries. |
| V2-M00-T04 Approve V2 scope and dependencies | process | — | Owner scope approval of the proposed changes in KICKOFF-AUDITS.md, plus the V1/V2 release-boundary rule. | — |
| V2-M00-T05 DevCenter V2 tracker integration | extend | External DevCenter site (source outside this repo); docs/ai/v1-tracker/ tracker data | Integrate through a docs/ai/devcenter/versions.json registry after the loader accepts the V2 schema and a V2 load failure cannot break V1. Coordinate with the DevCenter source owner. | The DevCenter exists outside this repo; do not build a second dashboard. |

### V2-M01: Data intelligence and quality

| Task | Class | Already on main | Proposed change | Resolved (do not schedule) |
|---|---|---|---|---|
| V2-M01-T01 Corporate action quality follow-up | reuse | services/split_adjustment.py, adjusted_prices.py, split_check.py; docs/architecture/464-split-adjustment.md; frontend AdminSplitSteps.tsx | Track #464 steps only; each step keeps its own freeze approval. No separate V2 work. | #464 already holds this work. |
| V2-M01-T02 Data provenance design | extend | db/models/market.py candle_corrections, candle_arrivals; services/identity/ledger.py (recipe-stamped); #818, #823 merged (#536 no-migration part and design) | Design builds on #536/#818/#823; provenance columns stay a migration gate. | Bar arrival time already exists (candle_arrivals.received_at); no ingested_at column needed. |
| V2-M01-T03 Permanent scan history design | extend | db/models/scan.py scan_runs (append-only, off by default); services/scan_summary.py, scan_rank_writer.py; workers/job_runs.py | Re-scope to: record the 15:45 legacy scan in scan_runs and decide when recording is switched on. Any new table is a migration gate. | Permanent scan history table already exists (scan_runs). |
| V2-M01-T04 Immutable snapshot design | extend | services/feature_snapshots.py; stored Brain runs + /brain/why?on= | Design only; the D18 overwrite lives in frozen brain/service.py (freeze gate). | Past decisions are already immutable in stored runs. |
| V2-M01-T05 Data quality diagnostics | reuse | services/data_quality_breakdown.py (5 components); source_freshness.py, scoring_coverage.py, scan_readiness.py, stock_data_checks.py; frontend StockDataChecks.tsx, AdminScoringData.tsx | Change to verification/exposure only. | Data quality is already split into components and shown. |
| V2-M01-T06 Unified research context | reuse | services/stock_intelligence.py (#390 single read contract); services/identity/intelligence_reads.py; test_390_views_agree.py | Extend stock_intelligence; no new context service. | One stock read contract already exists (#390). |

### V2-M02: Central intelligence evidence

| Task | Class | Already on main | Proposed change | Resolved (do not schedule) |
|---|---|---|---|---|
| V2-M02-T01 Evidence contract audit | reuse | brain/contracts.py (frozen), brain/evidence.py, score_evidence.py; why_not_trade.py, blocked_idea_reasons.py, what_would_change.py, no_score_reason.py, similar_case_evidence.py; api/v1/endpoints/brain.py /brain/why | Audit only. | — |
| V2-M02-T02 Authorized evidence retrieval | extend | brain.py can_read_book, readable_run; api/capability_gate.py, services/holding_privacy.py; test_brain_run_book_access.py, test_status_book_privacy.py | Thin read facade over existing access rules; no policy change. | — |
| V2-M02-T03 Historical explanation comparison | reuse | services/brain_changes.py, /brain/why?on=; services/brain_score_trail.py | Only arbitrary-date comparison is new. | Stored-record comparison already exists. |
| V2-M02-T04 Evidence completeness and contradictions | extend | services/score_consistency.py; brain_observatory/evidence.py, health.py | Add: observatory list endpoints filter by book (privacy gap noted in the #1011 review). | — |
| V2-M02-T05 Research evidence timeline | extend | services/research_lifecycle.py; services/identity/ledger.py; api/v1/endpoints/brain_observatory.py | Compose existing pieces; no new store. | — |
| V2-M02-T06 Cross-screen consistency | reuse | services/score_consistency.py (INT-06); test_score_consistency.py, test_390_views_agree.py | Extend surfaces only. | Cross-screen score consistency check already exists. |

### V2-M03: ML observability and diagnostics

| Task | Class | Already on main | Proposed change | Resolved (do not schedule) |
|---|---|---|---|---|
| V2-M03-T01 Model registry and lineage audit | reuse | services/model_registry.py, ml/registry.py, ml/model_card.py; services/admin_model_overview.py; frontend ModelRegistry.tsx, ModelLab.tsx | Audit only; ml/promotion.py stays owner-gated. | — |
| V2-M03-T02 Historical evaluation diagnostics | extend | api/v1/endpoints/ml.py, brain_observatory.py; brain_observatory/validation_verdicts.py; ml/holdout_registry.py | Must not open frozen holdouts in new ways. | — |
| V2-M03-T03 Train/serve and drift visibility | reuse | services/model_parity.py, model_drift.py, model_basis_drift.py, run_health.py; test_model_drift_all.py, test_model_parity.py | Link #266 and #526; at most a UI view. | Drift and parity already cover every active model. |
| V2-M03-T04 Model version and feature metadata | extend | ml/model_card.py, ml/feature_audit.py; services/model_registry.py | Small gap: documented feature descriptions. ml/features.py is frozen (read only). | — |
| V2-M03-T05 Frozen research gap register | reuse | docs/ai/v1-tracker/tracker.json deferred decisions; docs/ai/deferred/ | Fold into V2-M00-T02's register. | Duplicate of V2-M00-T02. |

### V2-M04: AI research assistant

| Task | Class | Already on main | Proposed change | Resolved (do not schedule) |
|---|---|---|---|---|
| V2-M04-T01 Assistant safety and contract | gap | Grounding sources: /brain/why, services/beginner_views.py, Learn page | Owner decision packet first: provider, data leaving the server, cost cap, wording, new secret, security-review, capability off by default. | — |
| V2-M04-T02 Evidence-grounded question answering | gap | — | Same gates as V2-M04-T01; no vector store (CLAUDE.md principle 1). | — |
| V2-M04-T03 Assistant evaluation suite | gap | Reusable role rigs: backend/scripts/e6_role_check.py, test_p0_role_matrix.py | Prompt-injection suite is new; reuse the role matrix. | — |
| V2-M04-T04 Assistant UI and feedback | gap | frontend/src/lib/capabilities.ts, trademind/ui.tsx | Needs the capability and owner decision first. | — |

### V2-M05: Research learning and evidence

| Task | Class | Already on main | Proposed change | Resolved (do not schedule) |
|---|---|---|---|---|
| V2-M05-T01 Historical outcome evidence audit | reuse | services/brain_observatory/ (outcomes, evidence, verdicts, baselines); brain/trial_journal.py, services/experiments/ | Audit only. | — |
| V2-M05-T02 Research journal and limitations | extend | brain/trial_journal.py, services/experiments/ledger.py; services/model_registry.py owner notes | A free-form journal table would be a migration gate. | — |
| V2-M05-T03 Observatory scale test design | reuse | services/paper_observatory.py (100-portfolio simulation); backend/scripts/load_test_349.py (#796 merged); V1 R06-T01 | Link #677, #379, #796 and V1 R06-T01. | Synthetic 100-account precedent already exists. |
| V2-M05-T04 Synthetic observatory scale verification | extend | load_test_349.py, test_load_test_349_guard.py | Synthetic only; PAPER_FORWARD_ENABLED stays off. | — |

### V2-M06: Application experience

| Task | Class | Already on main | Proposed change | Resolved (do not schedule) |
|---|---|---|---|---|
| V2-M06-T01 Screen and UX reuse audit | reuse | frontend/src/pages/ and frontend/src/trademind/pages/ | Audit only; screen consolidation is the #401/#403 owner decision. | — |
| V2-M06-T02 Research overview and profile | extend | trademind StockDetail.tsx, StockAnalysis.tsx, StockDataChecks.tsx | Extend the existing stock page; no third stock screen. | — |
| V2-M06-T03 Research and diagnostics navigation | extend | frontend/src/lib/capabilities.ts, core/capabilities.py | New navigation entries need registry entries (capability gate, ADR-003). | — |
| V2-M06-T04 Consistent screen evidence | reuse | test_390_views_agree.py, test_score_consistency.py; frontend Today.test.tsx | Verification only. | — |

### V2-M07: External educational research data

| Task | Class | Already on main | Proposed change | Resolved (do not schedule) |
|---|---|---|---|---|
| V2-M07-T01 Provider and licensing assessment | gap | Free sources already used: services/company_filings.py, market_feeds.py | Owner provider and licensing decision; link #333 and #311. | — |
| V2-M07-T02 Source adapter design | extend | services/company_filings.py, market_feeds.py; api/v1/endpoints/company.py | Reuse the adapter pattern; new feed tables are a migration gate. | — |
| V2-M07-T03 Synthetic source integration prototype | extend | test_company_filings.py, test_market_feeds.py | Fixtures only; no live feeds. | — |

### V2-M08: Platform reliability and scale

| Task | Class | Already on main | Proposed change | Resolved (do not schedule) |
|---|---|---|---|---|
| V2-M08-T01 Reliability and performance baseline | reuse | workers/job_runs.py, services/run_health.py, backup_freshness.py, server_health.py, ops_digest.py; .github/workflows/ uptime, daily-backup, restore-drill | Change to verification of existing tooling. | — |
| V2-M08-T02 Capability and rollback follow-ups | reuse | docs/ai/v1-tracker/tracker.json (#800, #875 minors) | Replace #335 (wrong scope) with two follow-up issues for the #800 and #875 minors (owner to approve opening them). | #335 is not the right anchor. |
| V2-M08-T03 Observability improvements | extend | core/error_watch.py, services/server_watch.py, ops_digest.py; api/v1/endpoints/alert_health.py | Only silent job gaps are new (#404). | — |
| V2-M08-T04 Performance and isolation tests | extend | backend/scripts/load_test_349.py (localhost-only guards); test_390_two_account_identity_isolation.py | Reuse the load-test script; never production. | — |
| V2-M08-T05 Recovery verification design | reuse | .github/workflows/restore-drill.yml; test_restore_drill_script.py, docs/BACKUP-OFFSITE.md | Design review only. | — |

### V2-M09: V2 integration and acceptance

| Task | Class | Already on main | Proposed change | Resolved (do not schedule) |
|---|---|---|---|---|
| V2-M09-T01 Integrated QA and regression | reuse | .github/workflows/test.yml, nightly.yml; backend/scripts/e6_role_check.py | V2 needs its own release candidate, never V1 RC bb62bb55. | — |
| V2-M09-T02 Release readiness and acceptance | process | AGENTS.md review and integration rules | Deploy stays owner-authorized and separate. | — |

### V2-M00: Architecture and foundation

| Task | Class | Already on main | Proposed change | Resolved (do not schedule) |
|---|---|---|---|---|
| V2-M00-T06 Architecture and API documentation reconciliation | extend * | docs/decisions/ADR-001..ADR-005; backend/tests/snapshots/openapi_v1.json, test_openapi_snapshot.py; docs/architecture/ | Reconcile with #418 and #397; reuse the OpenAPI snapshot rather than new API docs. | — |

### V2-M01: Data intelligence and quality

| Task | Class | Already on main | Proposed change | Resolved (do not schedule) |
|---|---|---|---|---|
| V2-M01-T07 Historical universe and point-in-time coverage | extend * | services/universe_eligibility.py, brain/eligibility_report.py; test_universe_eligibility_equals_brain.py | Track #770; wiring is in frozen brain/universe.py (freeze gate). | — |
| V2-M01-T08 Calendar and session integrity | extend * | Issue #315 (calendar and restart recovery) | Track #315; map calendar code at task start (existence check only in this audit). | — |
| V2-M01-T09 Source reconciliation assessment | deferred * | — | Wait for the provider decision (V2-M07-T01). | — |

### V2-M03: ML observability and diagnostics

| Task | Class | Already on main | Proposed change | Resolved (do not schedule) |
|---|---|---|---|---|
| V2-M03-T06 Model environment reproducibility | extend * | backend/constraints.txt, requirements-research.lock | Track #525 and #383; pinning production dependencies is production configuration (owner gate). | — |

### V2-M04: AI research assistant

| Task | Class | Already on main | Proposed change | Resolved (do not schedule) |
|---|---|---|---|---|
| V2-M04-T05 AI usage, resource and privacy controls | gap * | — | Part of the V2-M04 owner decision packet. | — |

### V2-M05: Research learning and evidence

| Task | Class | Already on main | Proposed change | Resolved (do not schedule) |
|---|---|---|---|---|
| V2-M05-T05 Unified historical validation view | extend * | brain_observatory/validation_verdicts.py; observatory endpoints | Track #351 and #266; compose existing views. | — |

### V2-M06: Application experience

| Task | Class | Already on main | Proposed change | Resolved (do not schedule) |
|---|---|---|---|---|
| V2-M06-T05 Notification preferences and delivery diagnostics | reuse * | notifications/ (alert_policy, failure_log, telegram); api/v1/endpoints/alert_health.py, notifications.py; test_verify_251_notifications.py, docs/verification/251-notifications.md | Verification of #251 only. | Notification preferences and delivery diagnostics already exist. |
| V2-M06-T06 Company research and fundamentals placeholders | extend * | StockDetail.tsx company card (fundamentals marked not connected); services/company_filings.py | Track #334; real fundamentals wait for the provider decision. | — |

### V2-M08: Platform reliability and scale

| Task | Class | Already on main | Proposed change | Resolved (do not schedule) |
|---|---|---|---|---|
| V2-M08-T06 Database schema and migration debt reconciliation | extend * | backend/scripts/check_alembic_drift.py (CI) | Track #422 and #423; every fix is a migration gate. | A schema-drift check already runs in CI. |
| V2-M08-T07 Job restart, retries and record integrity | extend * | workers/job_runs.py | Track #315 and #404. | — |
| V2-M08-T08 Legacy cleanup and consolidation audit | extend * | Issues #392-#405 (cleanup S0-S12) | Track the existing cleanup issues; #401/#403 need owner screen decisions; #405 waits for the freeze and sealed trial. | — |
| V2-M08-T09 Sanitized support diagnostics | reuse * | services/support_bundle.py, test_support_bundle.py | Verification of #376 against the existing bundle. | A sanitized support bundle already exists. |

### V2-M09: V2 integration and acceptance

| Task | Class | Already on main | Proposed change | Resolved (do not schedule) |
|---|---|---|---|---|
| V2-M09-T03 Cross-layer architecture and traceability acceptance | process * | — | Uses V2-M00-T06 output. | — |
