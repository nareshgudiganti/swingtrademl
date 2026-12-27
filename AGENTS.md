# TradeMind AI Engineering Rules

## Start here

This file is the repository entry point for Codex and other AI coding agents.
Project rules live in [`CLAUDE.md`](CLAUDE.md); read that file before writing code,
especially **Risk rules** and **Secrets and API keys**. Treat it as the source of
truth for project policy. The reminders below do not replace it.
The shared rules below add the owner's approval and agent-role requirements.

At the start of each task:

1. Read `CLAUDE.md` and the authoritative roadmap **`docs/ROADMAP.md`** (milestones
   M0–M7, the delivery workflow, owner decisions and verification evidence). Then
   check GitHub issues, PRs and board 2. `docs/ai/DEV-QUEUE.md` and
   `docs/ai/HANDOFF.md` in the main checkout are local working notes: never push
   them, and they never override `docs/ROADMAP.md` or GitHub.
2. Check `git status --short` and preserve existing user changes.
3. Read any more specific `AGENTS.md` instructions in the directories you touch.
4. Inspect the relevant implementation and tests before making a focused change.

## Shared rules

- Read existing code before proposing changes.
- Keep changes focused and backward-compatible.
- Do not overwrite another agent's work.
- Report verified findings with file and line references.
- Never read or expose secrets.
- Never access production systems without approval, including read-only checks.
  Codex never queries prod. The read-only `API_KEY` exception in `CLAUDE.md`
  applies to Claude Code only.
- Never deploy or push to `main` directly. Merge PRs only under the merge gate
  in `docs/ROADMAP.md` ("Delivery workflow") and with the owner's explicit
  approval of that PR (owner, 14 Dec 2026).
- Open every PR ready for review, never as a draft (owner, 10 Dec 2026). There is
  no owner-tick check.

## Claude Code

Default owner of implementation, refactoring, frontend development, and test
creation.

## Codex

Independent code audits, architecture verification and review, read-only, and
the auditor for milestone completion, critical changes, security, data integrity
and end-to-end verification (owner, 9 Dec 2026). Codex never edits feature code,
never deploys and never touches production.

## Review and merge loop (owner, 9 Dec 2026; full rules in `docs/ROADMAP.md`)

1. Claude implements on a branch from `main`, runs the targeted tests and opens a
   PR whose comment gives the head SHA, review verdict and exact test counts.
2. Reviews are risk-based (owner, 23 Dec 2026; see CLAUDE.md "Development operating model"): routine PRs get
   self-review, CI and ONE consolidated review round before merge; trading, risk, scoring, data integrity and
   point-in-time, auth, security and privacy, migrations and frozen files always get a specialist review. Label each finding:
   **Critical** (safety, security, data integrity, look-ahead, migration safety)
   or **Major** (wrong behaviour in the PR's scope, untested core path) block the
   merge; **Minor** (cosmetic, optional hardening, docs, out-of-scope edge cases)
   becomes a follow-up and never blocks. A re-check covers only the
   Critical/Major fixes. Codex writes findings with file and line to the PR or
   `docs/ai/REVIEW.md`.
3. **Merge gate:** required CI green (`ci-gate`, gitleaks) + no Critical/Major
   open.
   GitHub enforces this on `main` (owner, 27 Dec 2026): `gitleaks` and `ci-gate` are required, every review conversation must be resolved, administrators are included, auto-merge is off.
   Record every Critical or Major finding on the PR as an unresolved review conversation, not only in chat.
4. **Merge approval:** the owner merges every PR manually (23 Dec 2026), after required CI is green (`ci-gate`, gitleaks) and the review its risk class needs has no Critical or Major finding open. Agents never merge, auto-merge or deploy. PRs that change a
   migration, authentication or access control, trading-sensitive code or data
   integrity also need a Codex audit: they carry `codex-integration-queue`, are
   listed in `docs/ROADMAP.md` "Codex audit batch", and merge only after Codex
   reports no Critical/Major. `integration-blocked` marks a PR waiting on a fix.
5. No stacked PRs; update branches by merging `main` in, never by force-push.
   A merge does not deploy: a production deploy is a separate manual run that
   needs the owner's approval.

## TradeMind critical boundaries

- Protect model evaluation and experiment evidence.
- Avoid look-ahead leakage in financial market data.
- Preserve trading calendar correctness.
- Protect Brain decision and order execution separation.
- Preserve risk checks and trading safety controls.
- Require approval for schema migrations and model activation.

## Core platform standards

Full text in [`CLAUDE.md`](CLAUDE.md) ("Core platform standards") and `docs/decisions/README.md`. In short: a new
feature is one module in `core/modules.py` with its router mounted through `optional(...)`; respect the import
directions the boundary test enforces; the backend enforces access and the frontend only hides; use one `security_id`
per stock; put no business numbers in the frontend; answer the change-impact checklist before coding. Do not create or
renumber migrations without the lead and the owner's approval. Items marked *planned* there are proposals, not built.

## Safety reminders

- Keep trading in paper mode. Never enable live trading or place real orders.
- Do not loosen risk limits. Changes to order placement, sizing, stops, or limits
  require tests and owner approval before reaching `main`.
- `main` takes pull requests only, and merging does not deploy. Do not push to
  `main`, merge outside the merge gate, enable the deploy workflow or deploy
  unless the owner has authorized that action.
- Never read or display the root `.env` file or expose credentials. Use
  `.env.example` to inspect available settings. The shared rules above require
  approval for production access; credential-handling exceptions in `CLAUDE.md`
  do not grant that approval or permission to read secrets.
- Keep brain modules pure and point-in-time reads bounded by `as_of`. Preserve
  the existing v1 data and trading path.

## Working and verification

- Follow the architecture, branch, formatting, and testing rules in `CLAUDE.md`.
- Keep edits scoped to the task; do not overwrite unrelated work or use bare
  `git stash`.
- Format only touched backend files. Do not run Prettier on existing frontend
  files; use the TypeScript check specified in `CLAUDE.md`.
- Use `backend/.venv/Scripts/python.exe` for backend tests. Unset `API_KEY`,
  `DATABASE_URL`, `JWT_SECRET_KEY`, and `TRADING_MODE` in the test process as
  instructed in `CLAUDE.md`. Ensure Docker Postgres is running before DB tests.
- Consult the skills listed in `CLAUDE.md` when applicable. If a required skill
  is unavailable, report that limitation and do not claim to have used it.
- Verify the change before claiming success. For documentation-only edits,
  inspect the diff and run `git diff --check`; application tests are unnecessary.
- Finish with a plain-English summary of changes, checks performed, and any
  remaining limitations. Never claim a check passed unless it was run.

## Handoff

Milestone status, owner decisions and verification evidence live in `docs/ROADMAP.md`; task state lives on GitHub
(issues, PRs, board 2). `docs/ai/DEV-QUEUE.md` and `docs/ai/HANDOFF.md` are local working notes in the main checkout
(GitHub and `docs/ROADMAP.md` win when they disagree).
Update both before a session stops. Include the current branch, changed
files, test results, remaining issues, and the next agent's task. Update it only
when the session permits writes; during read-only reviews, provide proposed
handoff updates in the response.
