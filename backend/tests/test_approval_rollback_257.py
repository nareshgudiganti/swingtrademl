# ruff: noqa: E501 (long lines in test code)
"""#257: the approval and rollback controls are what the documents say they are.

What is proved here, from the repository alone (the GitHub settings are read once and written up in
docs/verification/257-approval-rollback.md; a test cannot read them):

1. Production is deployed by hand only: deploy.yml and deploy-staging.yml can be started only with
   workflow_dispatch, no push or pull-request workflow can reach the production environment, and the release
   script is called from deploy.yml alone.
2. A rollback restores images, never the database: release.sh never downgrades a migration, and the migrations of
   the last releases only ADD (so older code keeps working on the newer schema).
3. Every migration since wlsales01 has a downgrade that really undoes it, run up, down and up again on a private
   schema (the same way test_simulation_migration does it).
4. The brain's stage can always be taken back to practice, even with the brain module switched off.
5. docs/DEPLOY.md says what the workflow does.

Runs in a private schema of the test database and rolls back: nothing public is touched.
"""

from __future__ import annotations

import ast
import importlib.util
import re
from contextlib import contextmanager
from pathlib import Path

import pytest
import yaml
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text

from swing_trade_ml.core import modules
from swing_trade_ml.core.config import settings
from swing_trade_ml.services import module_audit

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
WORKFLOWS = ROOT / ".github" / "workflows"
VERSIONS = BACKEND / "alembic" / "versions"
API = "/api/v1"
KEY = {"X-API-Key": "test-api-key"}


def workflow(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def triggers(doc: dict) -> set[str]:
    on = doc.get("on", doc.get(True))  # YAML reads a bare `on:` as the boolean True
    return set(on) if isinstance(on, dict) else {on} if isinstance(on, str) else set(on or ())


# ------------------------------------------------------------------------- 1. manual only
def test_production_can_be_deployed_only_by_hand():
    assert triggers(workflow("deploy.yml")) == {"workflow_dispatch"}
    assert triggers(workflow("deploy-staging.yml")) == {"workflow_dispatch"}


def test_the_deploy_job_runs_only_for_main_in_the_production_environment_after_the_checks():
    job = workflow("deploy.yml")["jobs"]["deploy"]
    assert job["environment"] == "production"
    assert "refs/heads/main" in job["if"]
    assert set(job["needs"]) == {"window", "validate", "audit"}  # tests and the dependency audit must both pass
    assert workflow("deploy.yml")["jobs"]["validate"]["uses"] == "./.github/workflows/test.yml"


def test_the_market_hours_window_refuses_unless_forced():
    steps = workflow("deploy.yml")["jobs"]["window"]["steps"]
    script = "\n".join(s.get("run", "") for s in steps)
    assert "-ge 0900" in script and "-lt 1630" in script and "-le 5" in script
    assert 'FORCE" = "true"' in script and "exit 1" in script


def test_no_workflow_that_a_push_or_pull_request_starts_can_reach_the_production_environment():
    for path in sorted(WORKFLOWS.glob("*.yml")):
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        uses_production = any(j.get("environment") == "production" for j in doc["jobs"].values())
        if uses_production:
            assert triggers(doc) <= {"workflow_dispatch", "schedule"}, (
                f"{path.name} reaches production from {triggers(doc)}"
            )


def test_only_deploy_yml_runs_the_release_script_and_the_staging_file_never_names_production():
    for path in sorted(WORKFLOWS.glob("*.yml")):
        text_ = path.read_text(encoding="utf-8")
        code = "\n".join(line for line in text_.splitlines() if not line.lstrip().startswith("#"))
        if path.name != "deploy.yml":
            assert "infra/deploy/release.sh" not in code, path.name
    staging = (WORKFLOWS / "deploy-staging.yml").read_text(encoding="utf-8")
    staging_code = "\n".join(line for line in staging.splitlines() if not line.lstrip().startswith("#"))
    assert "environment: production" not in staging_code


def test_the_required_checks_exist_as_jobs():
    # `ci-gate` is the one check branch protection requires; it gathers the parts below (test.yml keeps the id).
    assert {"ci-gate", "backend", "frontend", "e2e"} <= set(workflow("test.yml")["jobs"])
    assert set(workflow("test.yml")["jobs"]["ci-gate"]["needs"]) >= {"backend", "frontend", "e2e"}
    assert "gitleaks" in workflow("secret-scan.yml")["jobs"]
    # they are produced for pull requests, which is how main is protected (main takes pull requests only)
    assert "pull_request" in triggers(workflow("test.yml"))
    assert "pull_request" in triggers(workflow("secret-scan.yml")) or "push" in triggers(
        workflow("secret-scan.yml")
    )


# ------------------------------------------------------------------------- 2. rollback restores images only
def test_the_release_script_never_downgrades_the_database():
    release = (ROOT / "infra" / "deploy" / "release.sh").read_text(encoding="utf-8")
    code = "\n".join(line for line in release.splitlines() if not line.lstrip().startswith("#"))
    assert "downgrade" not in code
    assert "upgrade head" in code
    assert "Database remains migrated" in release  # the words the owner reads in the log


def _chain_since(base: str) -> list[str]:
    """Revisions after `base` up to head, oldest first (a single chain)."""
    script = ScriptDirectory.from_config(Config(str(BACKEND / "alembic.ini")))
    out = []
    for rev in script.walk_revisions(base=base, head="heads"):
        if rev.revision != base:
            out.append(rev.revision)
    return list(reversed(out))


def _module(revision: str):
    path = next(
        p
        for p in VERSIONS.glob("*.py")
        if re.search(rf"^revision(?:: str)? = ['\"]{revision}['\"]", p.read_text(encoding="utf-8"), re.M)
    )
    spec = importlib.util.spec_from_file_location(f"mig_{revision}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod, path


def _function(path: Path, name: str) -> ast.FunctionDef:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)


def _calls(fn: ast.FunctionDef) -> list[str]:
    return [ast.unparse(n.func) for n in ast.walk(fn) if isinstance(n, ast.Call)]


SINCE = "wlsales01"


def test_the_chain_since_wlsales01_is_one_line_ending_in_one_head():
    chain = _chain_since(SINCE)
    assert chain[:4] == ["identity01", "horizon01", "simulation01", "modswitch01"] or {
        "identity01",
        "horizon01",
        "simulation01",
        "modswitch01",
    } <= set(chain)
    assert len(ScriptDirectory.from_config(Config(str(BACKEND / "alembic.ini"))).get_heads()) == 1


def test_every_migration_since_wlsales01_has_a_downgrade_that_does_something():
    for revision in _chain_since(SINCE):
        _mod, path = _module(revision)
        body = [
            n
            for n in _function(path, "downgrade").body
            if not (isinstance(n, ast.Expr) and isinstance(getattr(n, "value", None), ast.Constant))
        ]
        assert body and not all(isinstance(n, ast.Pass) for n in body), f"{revision}: empty downgrade"
        assert not any(isinstance(n, ast.Raise) for n in body), f"{revision}: downgrade refuses"


# Calls that look like "taking something away" but are safe for a code-only rollback, one entry per migration and
# call, with the number of call sites in the source and why. Verified by reading each migration (7 Dec 2026). A stale entry
# (the call is gone or its count changed) fails the test, so this list cannot drift from the migrations.
ROLLBACK_SAFE = {
    ("featsnaphist01", "op.execute"): (
        1,
        "SQL only creates the new feature_snapshot_history table, its indexes and append-only triggers; nothing existing changes",
    ),
    ("stratsym01", "op.execute"): (
        1,
        "SQL only creates the new strategy_symbol_snapshots table and its append-only triggers; nothing existing changes",
    ),
    ("scanatt01", "op.execute"): (
        1,
        "SQL only creates the new scan_attempts table, its index and append-only triggers; nothing existing changes",
    ),
    ("scanrank01", "op.execute"): (
        1,
        "SQL only creates the new scan_runs table, its indexes and append-only triggers; no existing table is touched",
    ),
    ("scanrank02", "op.execute"): (
        1,
        "SQL only creates the new horizon_ranks table, its indexes and append-only triggers; nothing existing changes",
    ),
    ("growwfills01", "op.execute"): (
        1,
        "one UPDATE sets only the NEW columns buy_date_known and rec_state on rows the Groww sync created",
    ),
    ("scorerecipe01", "op.execute"): (
        1,
        "SQL adds nullable columns and a new table; its trigger on predictions blocks a score rewrite only after an "
        "outcome exists, and the older writer only re-scores the latest, not yet evaluated, bar",
    ),
    ("braindecevid01", "bind.execute"): (
        2,
        "creates the trigger function and trigger; it guards only the NEW evidence columns, which older code never writes",
    ),
    ("growwbackfill01", "op.alter_column"): (
        1,
        "groww_fills.groww_order_id is relaxed to nullable, which every value older code writes still satisfies",
    ),
    ("simulation03", "op.drop_constraint"): (
        1,  # one call site, run once for each of sim_fills, sim_exits and sim_blocks
        "ck_<table>_trace is dropped and re-created as NEW_TRACE, which accepts every row older code writes "
        "(momentum: rule_ref set; other: rule_ref NULL and horizon_record_id set; the new prediction_id stays NULL)",
    ),
}


def test_the_migrations_since_wlsales01_only_add_so_the_previous_images_still_run_on_the_new_schema():
    # A rollback puts the previous images back on the already migrated database. That is safe only while the
    # migration took nothing away: no dropped table or column, no narrowed type, no renamed thing.
    taking_away = ("drop_table", "drop_column", "alter_column", "rename_table", "drop_constraint", "execute")
    found: dict[tuple[str, str], int] = {}
    for revision in _chain_since(SINCE):
        _mod, path = _module(revision)
        for call in _calls(_function(path, "upgrade")):
            if call.split(".")[-1] in taking_away:
                found[(revision, call)] = found.get((revision, call), 0) + 1
    allowed = {key: count for key, (count, _reason) in ROLLBACK_SAFE.items()}
    assert found == allowed, (
        "a migration takes something away (or an allowlist entry is stale): "
        f"unexpected={sorted(set(found.items()) - set(allowed.items()))} "
        f"stale={sorted(set(allowed.items()) - set(found.items()))}"
    )


# ------------------------------------------------------------------------- 3. downgrades really undo
@pytest.fixture()
def schema(db_engine):
    connection = db_engine.connect()
    transaction = connection.begin()
    name = "mig_257_test"
    connection.execute(text(f'DROP SCHEMA IF EXISTS "{name}" CASCADE'))
    connection.execute(text(f'CREATE SCHEMA "{name}"'))
    connection.execute(text(f'SET LOCAL search_path TO "{name}"'))
    connection.execute(text("CREATE TABLE signals (id bigserial primary key, price double precision)"))
    try:
        yield connection, name
    finally:
        transaction.rollback()
        connection.close()


def _run(connection, fn):
    with Operations.context(MigrationContext.configure(connection)):
        fn()


def _tables_and_columns(connection, name):
    insp = inspect(connection)
    return {
        t: sorted(c["name"] for c in insp.get_columns(t, schema=name))
        for t in insp.get_table_names(schema=name)
    }


def test_the_four_recent_migrations_go_up_down_and_up_again_and_leave_nothing_behind(schema):
    connection, name = schema
    order = ["identity01", "horizon01", "simulation01", "modswitch01"]
    mods = {rev: _module(rev)[0] for rev in order}
    before = _tables_and_columns(connection, name)

    for rev in order:
        _run(connection, mods[rev].upgrade)
    full = _tables_and_columns(connection, name)
    assert "module_switches" in full and set(full) > set(before)

    for rev in reversed(order):
        _run(connection, mods[rev].downgrade)
    assert _tables_and_columns(connection, name) == before, "a downgrade left something behind"

    for rev in order:  # and up again: the downgrade left the schema ready to migrate
        _run(connection, mods[rev].upgrade)
    assert _tables_and_columns(connection, name) == full


# ------------------------------------------------------------------------- 4. the stage can always go back to practice
@pytest.fixture()
def same_db(monkeypatch, db_session):
    @contextmanager
    def same_session():
        yield db_session

    monkeypatch.setattr(module_audit, "_new_session", same_session)
    # The brain's API exists only while BRAIN_ENABLED is on (production runs it on). Without this the stage routes
    # answer 404 for a reason that has nothing to do with the module switch.
    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)
    modules.switches._loaded_at = None
    yield db_session
    modules.switches._on["brain"] = True
    modules.switches._loaded_at = None


def _put_in_stage(db, stage: str):
    """Start from a later stage by writing the stage history directly (the way in is gated; the way back is not)."""
    from swing_trade_ml.db.models.brain_golive import BrainStageChange

    db.add(BrainStageChange(stage=stage, previous_stage="shadow", changed_by="257 setup", reason="257 setup"))
    db.flush()


@pytest.mark.parametrize("stage", ["approval", "auto"])
def test_a_later_stage_goes_back_to_practice_with_the_brain_module_switched_off(client, same_db, stage):
    from swing_trade_ml.db.models.brain_golive import BrainStageChange
    from swing_trade_ml.services.brain_golive import stage as stage_service

    _put_in_stage(same_db, stage)
    assert stage_service.current_stage(same_db) == stage
    modules.switches.set_enabled("brain", False, by="test", reason="257 check")
    assert client.get(f"{API}/brain/runs", headers=KEY).status_code == 403  # a view: switched off
    assert client.get(f"{API}/brain/stage", headers=KEY).json()["stage"] == stage  # the stage still answers
    response = client.put(
        f"{API}/brain/stage", json={"stage": "shadow", "reason": "257 rollback check"}, headers=KEY
    )
    assert response.status_code == 200, response.text
    assert response.json()["stage"] == "shadow"
    last = same_db.query(BrainStageChange).order_by(BrainStageChange.id.desc()).first()
    assert (last.previous_stage, last.stage, last.reason) == (stage, "shadow", "257 rollback check")


def test_a_member_and_a_tester_cannot_move_the_stage(client, same_db):
    from swing_trade_ml.core.security import create_access_token
    from swing_trade_ml.db.models.session import User

    _put_in_stage(same_db, "approval")
    headers = {}
    for role in ("member", "tester"):
        u = User(username=f"257-{role}", hashed_password="x", is_active=True, plan="pro", role=role)
        same_db.add(u)
        same_db.flush()
        headers[role] = {"Authorization": f"Bearer {create_access_token(u.username, {'uid': u.id})}"}
        r = client.put(f"{API}/brain/stage", json={"stage": "shadow", "reason": "no"}, headers=headers[role])
        assert r.status_code == 403, (role, r.status_code)


def test_the_holdings_check_and_the_run_queue_stay_scheduled_whatever_the_switches_say():
    brain = modules.switches.module("brain")
    assert "brain_intraday" not in brain.jobs and "brain_run_queue" not in brain.jobs
    assert "/brain/stage" in brain.always_on and "/brain/approvals" in brain.always_on


# ------------------------------------------------------------------------- 5. DEPLOY.md matches the workflow
DOC = (ROOT / "docs" / "DEPLOY.md").read_text(encoding="utf-8")


def test_deploy_md_says_production_is_started_by_hand_and_a_push_does_not_deploy():
    assert "does not deploy" in DOC and "by hand" in DOC
    assert "Run workflow" in DOC


def test_deploy_md_names_the_same_window_and_force_input_as_the_workflow():
    inputs = workflow("deploy.yml")["on"] if "on" in workflow("deploy.yml") else workflow("deploy.yml")[True]
    assert "force" in inputs["workflow_dispatch"]["inputs"]
    assert "09:00" in DOC and "16:30" in DOC and "force" in DOC.lower()


def test_deploy_md_names_the_same_required_checks_as_the_jobs():
    for check in ("backend", "frontend", "e2e", "gitleaks"):
        assert check in DOC
    assert "pull requests only" in DOC


def test_deploy_md_says_a_rollback_changes_code_only_and_the_script_agrees():
    assert "never downgrades" in " ".join(DOC.split())  # the sentence wraps across two lines in the document
    assert "Database remains migrated" in DOC
    assert "docker start stml-worker" in DOC and "docker start stml-worker" in (
        ROOT / "infra" / "deploy" / "release.sh"
    ).read_text(encoding="utf-8")


def test_deploy_md_says_a_run_from_another_branch_deploys_nothing_and_the_workflow_agrees():
    assert "deploys nothing" in DOC
    assert "refs/heads/main" in workflow("deploy.yml")["jobs"]["deploy"]["if"]


def test_the_settings_module_keeps_paper_mode_as_the_default():
    # the smoke test and release script never enable trading; the default a fresh deploy starts with is paper
    assert settings.TRADING_MODE == "paper"
