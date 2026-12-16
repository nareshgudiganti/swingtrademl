# TradeMind V2 release tracker

**16 Dec 2026 | Proposed scope | Read-only kickoff ready**

V1 remains a separate acceptance track. The proposed V1 RC is `bb62bb55`. This tracker does not approve deployment or alter V1 gates. The source of task status is [tracker.json](tracker.json); [repository roadmap](../../ROADMAP.md) and engineering rules remain authoritative.

## Baseline

- 44 proposed task records across 10 milestones; 3 ready for read-only audit, 41 dependency-blocked. No V2 implementation or acceptance evidence credited yet.
- Overall percentage: **not applicable until scope approval**. Existing V1 functionality must be mapped before any claim of a missing feature.
- Keep the existing modular backend and centralized evidence architecture. All new work is research/educational and read-only with respect to financial execution.

## Milestones

| Milestone | Scope | Priority | Candidate tasks |
|---|---|---|---:|
| V2-M00 | Architecture and foundation | P0 | 5 |
| V2-M01 | Data intelligence and quality | P0 | 6 |
| V2-M02 | Central intelligence evidence | P0 | 6 |
| V2-M03 | ML observability and diagnostics | P0 | 5 |
| V2-M04 | AI research assistant | P1 | 4 |
| V2-M05 | Research learning and evidence | P1 | 4 |
| V2-M06 | Application experience | P1 | 4 |
| V2-M07 | External educational research data | P2 | 3 |
| V2-M08 | Platform reliability and scale | P1 | 5 |
| V2-M09 | V2 integration and acceptance | P0 | 2 |

## Task inventory

### V2-M00 — Architecture and foundation

| Task | Requirement | Dependency | Status |
|---|---|---|---|
| V2-M00-T01 | Audit current capability inventory | None | Ready: read-only |
| V2-M00-T02 | Audit V1 deferred requirements | None | Ready: read-only |
| V2-M00-T03 | Audit boundaries and V1 isolation | None | Ready: read-only |
| V2-M00-T04 | Approve V2 scope and dependencies | V2-M00-T01, V2-M00-T02, V2-M00-T03 | Blocked: dependency/approval |
| V2-M00-T05 | DevCenter V2 tracker integration | V2-M00-T04 | Blocked: dependency/approval |

### V2-M01 — Data intelligence and quality

| Task | Requirement | Dependency | Status |
|---|---|---|---|
| V2-M01-T01 | Corporate action quality follow-up | V2-M00-T04 | Blocked: dependency/approval |
| V2-M01-T02 | Data provenance design | V2-M00-T04 | Blocked: dependency/approval |
| V2-M01-T03 | Permanent scan history design | V2-M00-T04 | Blocked: dependency/approval |
| V2-M01-T04 | Immutable snapshot design | V2-M00-T04 | Blocked: dependency/approval |
| V2-M01-T05 | Data quality diagnostics | V2-M00-T04 | Blocked: dependency/approval |
| V2-M01-T06 | Unified research context | V2-M01-T05, V2-M01-T02 | Blocked: dependency/approval |

### V2-M02 — Central intelligence evidence

| Task | Requirement | Dependency | Status |
|---|---|---|---|
| V2-M02-T01 | Evidence contract audit | V2-M00-T04 | Blocked: dependency/approval |
| V2-M02-T02 | Authorized evidence retrieval | V2-M02-T01, V2-M01-T06 | Blocked: dependency/approval |
| V2-M02-T03 | Historical explanation comparison | V2-M02-T02 | Blocked: dependency/approval |
| V2-M02-T04 | Evidence completeness and contradictions | V2-M02-T02 | Blocked: dependency/approval |
| V2-M02-T05 | Research evidence timeline | V2-M02-T03, V2-M02-T04 | Blocked: dependency/approval |
| V2-M02-T06 | Cross-screen consistency | V2-M02-T05 | Blocked: dependency/approval |

### V2-M03 — ML observability and diagnostics

| Task | Requirement | Dependency | Status |
|---|---|---|---|
| V2-M03-T01 | Model registry and lineage audit | V2-M00-T04 | Blocked: dependency/approval |
| V2-M03-T02 | Historical evaluation diagnostics | V2-M03-T01 | Blocked: dependency/approval |
| V2-M03-T03 | Train/serve and drift visibility | V2-M03-T01 | Blocked: dependency/approval |
| V2-M03-T04 | Model version and feature metadata | V2-M03-T01 | Blocked: dependency/approval |
| V2-M03-T05 | Frozen research gap register | V2-M00-T04 | Blocked: dependency/approval |

### V2-M04 — AI research assistant

| Task | Requirement | Dependency | Status |
|---|---|---|---|
| V2-M04-T01 | Assistant safety and contract | V2-M02-T01 | Blocked: dependency/approval |
| V2-M04-T02 | Evidence-grounded question answering | V2-M04-T01, V2-M02-T02 | Blocked: dependency/approval |
| V2-M04-T03 | Assistant evaluation suite | V2-M04-T02 | Blocked: dependency/approval |
| V2-M04-T04 | Assistant UI and feedback | V2-M04-T03 | Blocked: dependency/approval |

### V2-M05 — Research learning and evidence

| Task | Requirement | Dependency | Status |
|---|---|---|---|
| V2-M05-T01 | Historical outcome evidence audit | V2-M00-T04, V2-M03-T01 | Blocked: dependency/approval |
| V2-M05-T02 | Research journal and limitations | V2-M05-T01, V2-M02-T02 | Blocked: dependency/approval |
| V2-M05-T03 | Observatory scale test design | V2-M05-T01 | Blocked: dependency/approval |
| V2-M05-T04 | Synthetic observatory scale verification | V2-M05-T03 | Blocked: dependency/approval |

### V2-M06 — Application experience

| Task | Requirement | Dependency | Status |
|---|---|---|---|
| V2-M06-T01 | Screen and UX reuse audit | V2-M00-T04 | Blocked: dependency/approval |
| V2-M06-T02 | Research overview and profile | V2-M06-T01, V2-M02-T05 | Blocked: dependency/approval |
| V2-M06-T03 | Research and diagnostics navigation | V2-M06-T01, V2-M03-T03, V2-M05-T02 | Blocked: dependency/approval |
| V2-M06-T04 | Consistent screen evidence | V2-M06-T02, V2-M06-T03, V2-M02-T06 | Blocked: dependency/approval |

### V2-M07 — External educational research data

| Task | Requirement | Dependency | Status |
|---|---|---|---|
| V2-M07-T01 | Provider and licensing assessment | V2-M00-T04 | Blocked: dependency/approval |
| V2-M07-T02 | Source adapter design | V2-M07-T01, V2-M01-T06 | Blocked: dependency/approval |
| V2-M07-T03 | Synthetic source integration prototype | V2-M07-T02 | Blocked: dependency/approval |

### V2-M08 — Platform reliability and scale

| Task | Requirement | Dependency | Status |
|---|---|---|---|
| V2-M08-T01 | Reliability and performance baseline | V2-M00-T04 | Blocked: dependency/approval |
| V2-M08-T02 | Capability and rollback follow-ups | V2-M08-T01 | Blocked: dependency/approval |
| V2-M08-T03 | Observability improvements | V2-M08-T01 | Blocked: dependency/approval |
| V2-M08-T04 | Performance and isolation tests | V2-M08-T01, V2-M02-T02 | Blocked: dependency/approval |
| V2-M08-T05 | Recovery verification design | V2-M08-T01 | Blocked: dependency/approval |

### V2-M09 — V2 integration and acceptance

| Task | Requirement | Dependency | Status |
|---|---|---|---|
| V2-M09-T01 | Integrated QA and regression | V2-M01-T06, V2-M02-T06, V2-M03-T04, V2-M04-T04, V2-M05-T04, V2-M06-T04, V2-M07-T03, V2-M08-T03, V2-M08-T04, V2-M08-T05 | Blocked: dependency/approval |
| V2-M09-T02 | Release readiness and acceptance | V2-M09-T01 | Blocked: dependency/approval |

## Evidence and acceptance

Each task has explicit scope, prerequisites, acceptance criteria and applicable gates in the JSON. Confirm a gate only with a dated source/test/PR/review/deployment/acceptance reference, as applicable. Do not mark work completed from a merge alone. Keep research status separate from software acceptance.
