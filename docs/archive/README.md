# Archive

Files here are **outdated but kept for history**. They were moved with `git mv` (history follows), never deleted.
Do not use them to decide anything. Each Markdown file starts with an "ARCHIVED" banner.
Signed protocols, amendments, evidence and specs are records and are **not** archived (see `docs/README.md`).

| Old path | Now at | Archived | Why it is outdated | Replaced by |
|---|---|---|---|---|
| `render.yaml` | `docs/archive/render.yaml` | 2026-11-21 | Describes a Render deployment; production runs on a DigitalOcean droplet. | `docs/DEPLOY.md` (with `docker-compose.prod.yml` and the deploy workflow) |
| `docs/PROJECT_CONTEXT.md` | `docs/archive/PROJECT_CONTEXT.md` | 2026-11-21 | Written 2026-09-15; still says Render and older limits. | `docs/architecture/CURRENT-STATE.md`, `docs/architecture/TRADEMIND-SOLUTION-OVERVIEW.md` |
| `project_understanding.md` (repo root) | `docs/archive/project_understanding.md` | 2026-11-21 | Early walkthrough with stale limits and features; nothing linked to it. | `docs/architecture/TRADEMIND-SOLUTION-OVERVIEW.md`, `docs/architecture/CURRENT-STATE.md` |
| `docs/ROADMAP_TRACKER.md` | `docs/archive/ROADMAP_TRACKER.md` | 2026-11-21 | Superseded by the project completion matrix. | `docs/brain/PROJECT_COMPLETION_MATRIX.md`, `docs/architecture/CURRENT-STATE.md` |
| `.github/agents/swing-trading-maintainer.agent.md` | `docs/archive/swing-trading-maintainer.agent.md` | 2026-12-21 | A Sept 2026 agent profile that overlaps AGENTS.md and CLAUDE.md; nothing referenced it. | `AGENTS.md`, `CLAUDE.md` |
| `backend/scripts/sector_coverage_report.py` | `docs/archive/scripts/sector_coverage_report.py` | 2026-12-21 | One-off sector-research report; no test, import or hash sheet names it. Its output files stay in `docs/brain/evidence/sector_prep/` (the signed SX protocols name the output `sector_coverage_sx.json`, not the script). | the committed output files |
| `backend/scripts/sector_reconcile_report.py` | `docs/archive/scripts/sector_reconcile_report.py` | 2026-12-21 | One-off sector-research report; the module `ml/sector_reconcile.py` that tests and hash sheets use is not moved. | `ml/sector_reconcile.py` |

Some older signed or dated records still mention the old paths (for example `docs/superpowers/specs/*`,
`docs/superpowers/research/2026-09-13-digitalocean-migration-plan.md`, `docs/brain/evidence/model_artifact_backup.md`).
They were left unchanged on purpose; read those mentions as pointing into this folder.
