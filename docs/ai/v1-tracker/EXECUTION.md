# Claude / ChatGPT — V1 tracker execution

Read [RELEASE-TRACKER.md](RELEASE-TRACKER.md) and [tracker.json](tracker.json), then the existing CLAUDE.md, AGENTS.md and docs/ROADMAP.md. Existing authority, branch rules, owner gates and independent review remain in force. This proposal does not change staffing policy by itself.

## First session (one-time)
1. Read the current checkout's local queue/handoff without publishing them. Confirm exact main/RC SHA, relevant PRs and current release acceptance evidence. Continue existing release obligations.
2. Reconcile architecture-flow anchors against the pinned checkout; reuse existing audit. Map existing issues and held PRs to unique tasks; do not duplicate work. Validate dependencies (missing IDs/cycles), scope and acceptance criteria.
3. Present one concise owner decision packet: mandatory V1 scope, remaining dependencies, M5 engineering vs research verdict and deferred M6/parked items. Get one-time approval before treating proposed release order as binding.
4. Preserve current release freeze: future held PRs do not join RC. Verify release safety and get owner deployment approval. Do not access production without existing authorization.

## Regular session prompt
Read CLAUDE.md, AGENTS.md, docs/ROADMAP.md and docs/ai/v1-tracker/tracker.json. Resume the current approved task or select the next dependency-ready task. Read only relevant code and issues; reuse existing PRs. Complete the smallest remaining requirement, test, preserve required independent reviews and owner gates, update evidence and checkpoint. Stop on genuine blockers; do not re-audit the whole repository.

## Update rules
- tracker.json is structured presentation data, not a replacement for GitHub status or roadmap. Derive Markdown view from it; never maintain two independent statuses. A PR URL only proves the metadata observed; attach exact test, review, deployment and acceptance evidence for each gate.
- Score each task by sum of confirmed gate weights. Unknown/reported/pending earn zero documented credit, not a claim of no work. Verification-only tasks use their own profile. 100% requires every applicable gate. Do not count one task twice across layers/flows. Show accepted task count separately. Calculate total only when approved mandatory scope is complete; label denominator and any scope change. Release gates are separate from task score.
- Append dated snapshots to progress-history.json only after meaningful changes, retaining the old record. Never invent earlier percentages. Report scope changes separately from progress.
- Re-check GitHub before selecting; skip merged implementation, verify missing evidence. Block unapproved/deferred work; choose approved independent work if useful. Preserve held PRs and do not merge/deploy automatically.
- All work stays paper-only/synthetic where applicable. Never change frozen experiments, model behavior, policies, migrations, access controls or production without required approval. No real-money execution.
- Repository is public: publish only sanitized evidence; no private local notes, secrets, credentials, host/backup locations, raw security logs or customer data.
- Do not introduce a new orchestration service or dashboard runtime. ChatGPT can read the published tracker and compute views on request; no live auto-sync is implied.

## Continue development (12 Dec 2026; production and merge rule updated 23 Dec 2026)
Release track: R01 deployed, acceptance pending. Record E1, E2, E6, E8, the P4b evening and morning checks and the morning Kite login with evidence, or keep them pending; never mark R01 accepted.

Development track (owner process change, 12 Dec 2026): R01 acceptance no longer blocks development merges. Work the open PRs in dependency order; the owner merges every PR manually after required CI on the PR head and the review its risk class needs, with no open Critical or Major findings (owner, 23 Dec 2026; CLAUDE.md "Development operating model"). Before merging, re-run shared checks (for example the OpenAPI snapshot) against current `main`. Do not deploy: production runs `96dfca22` (deployed 21 Dec 2026); every further deployment needs separate owner approval, and deploys are currently blocked by the dependency audit (see RELEASE-TRACKER.md Snapshot, 23 Dec). Open PRs and their needs: [RELEASE-TRACKER.md](RELEASE-TRACKER.md#continue-development).
