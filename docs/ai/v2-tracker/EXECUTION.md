# V2 execution and DevCenter integration

## Start now (parallel read-only work)

1. **V2-M00-T01:** capability inventory — map existing code and tests, reuse first.
2. **V2-M00-T02:** deferred work reconciliation — link existing issues; do not duplicate them.
3. **V2-M00-T03:** architecture and V1 isolation — document boundaries, permissions and frozen paths.

The Feature Manager reconciles these into V2-M00-T04 and obtains dated scope approval. Identify up to three ready tasks per lane after each completed dependency, but do not invent work or bypass gates. V1 verification continues separately. No other candidate is authorized for implementation simply by appearing in the tracker.

## DevCenter integration contract (V2-M00-T05)

- Locate the actual DevCenter source and deployment ownership first. Do not assume the website consumes this JSON automatically.
- Version selector: V1 and V2 use separate data files and independent progress, milestone and task IDs.
- Summary: candidate/approved tasks, verified complete, in progress, ready, blocked, held, deferred. Show scope approval state and evidence date; unknown percentage is displayed as “scope not approved”.
- Task detail: requirement, dependencies, existing code references, issue/PR links, gate checklist, evidence, owner decisions, acceptance criteria, next action.
- Progress: compute only from confirmed evidence on applicable gates and approved tasks. Do not count proposals as completed or silently treat unknown as failure.
- Continue Development: display dependency-ready tasks with applicable approvals and concise handoff; no auto-merge/deploy or financial execution controls.
- Keep V1 view and production RC unchanged. Verify both versions with fixtures, mobile/desktop and missing-data states before separately approved deployment.

## Governance

Follow AGENTS.md, CLAUDE.md and docs/ROADMAP.md. No standing merge approval. Do not push to main directly, alter V1 frozen files or run production operations. Use existing modules, storage and permissions; no new services by default. The tracker is a proposal, not an authoritative replacement for the roadmap. On scope approval, reconcile milestones with the roadmap via a reviewed PR. Local handoff and queue stay local.
