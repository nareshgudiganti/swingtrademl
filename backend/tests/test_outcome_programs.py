# ruff: noqa: E501 (one line per program)
"""V3-B-02 slice 2: which programs read results, and does each ask whether its days are reserved?

It must run on a pull request that only adds a line to RESERVED-DATES.jsonl: GitHub picks it because it names that file.

`PROGRAMS` names every program with a command line, and every file that calls one of the functions that turn prices into
results. A new one fails here until somebody decides what it is. It reads source text only: no database, no data.

  ASKS    calls the guard of `ml/reserved_dates.py` before it opens the database
  SIGNED  belongs to a signed, written or finished test with its own rules and dates; never changed
  OPEN    reads results and does NOT ask yet. No real day may be reserved while one of these is left (V3-B-02 slice 4)
  PART    has no command of its own; the programs that use it are listed here
  NONE    reads no results of ideas or models

The list holds the programs that WORK OUT results. Screens and reports that only show stored results are listed and closed
in slice 4; `STORED_RESULTS_ARE_HIDDEN` stays False until then, which also blocks a reservation.
"""

from __future__ import annotations

import ast
import importlib.util
import json
from datetime import date
from pathlib import Path

import pytest

import swing_trade_ml.db.session as session
from swing_trade_ml.brain import (
    bad_market,
    cost_stress,
    horizon_grid,
    module_ablation,
    ranking_diagnostics,
    scoreboard,
    wait_check,
)
from swing_trade_ml.ml import reserved_dates as rd

BACKEND = Path(__file__).resolve().parents[1]
SRC = BACKEND / "src" / "swing_trade_ml"
ASKS, SIGNED, OPEN, PART, NONE = "asks", "signed", "open", "part", "none"

PROGRAMS: dict[str, str] = {
    "brain/bad_market.py": ASKS,
    "brain/cost_stress.py": ASKS,
    "brain/horizon_grid.py": ASKS,
    "brain/module_ablation.py": ASKS,
    "brain/ranking_diagnostics.py": ASKS,
    "brain/scoreboard.py": ASKS,
    "brain/wait_check.py": ASKS,
    "brain/five_day.py": SIGNED,
    "brain/lanes/h05_cli.py": SIGNED,
    "brain/lanes/h05_power.py": SIGNED,
    "brain/lanes/h05_rules.py": SIGNED,
    "brain/lanes/h05_service.py": SIGNED,
    "brain/lanes/r4_5d_run.py": SIGNED,
    "brain/lanes/r4_d1a_run.py": SIGNED,
    "brain/pause_check.py": SIGNED,  # pause-check-v1, fixed to data up to 7 Sep 2026
    "brain/phase_b.py": SIGNED,
    "brain/phase_b_finish.py": SIGNED,
    "brain/selection_lab.py": SIGNED,
    "brain/selection_lab_run.py": SIGNED,
    "brain/selection_lab_start.py": SIGNED,
    "brain/ten_day.py": SIGNED,
    "ml/sector_walkforward.py": SIGNED,
    "scripts/research/r220_per_pattern.py": SIGNED,
    "scripts/sx5_run.py": SIGNED,
    "scripts/sx_idea_rule_simulation.py": SIGNED,
    "scripts/sx_mde_estar_analysis.py": SIGNED,
    "scripts/sx_power_analysis.py": SIGNED,
    "api/v1/endpoints/backtest.py": OPEN,
    "api/v1/endpoints/brain.py": OPEN,
    "api/v1/endpoints/lanes.py": OPEN,
    "api/v1/endpoints/ml.py": OPEN,
    "brain/horizon_memory.py": OPEN,
    "brain/horizon_outcomes.py": OPEN,
    "brain/modules/m05_memory/store.py": OPEN,
    "brain/modules/m09_learn/learn.py": OPEN,
    "brain/modules/m09_learn/scoring.py": OPEN,
    "brain/pit_replay.py": OPEN,  # written protocol ps12, but takes any dates: the owner decides before a reservation
    "brain/portfolio_sim.py": OPEN,  # frozen by fd-protocol-v1, but takes any dates: the owner decides before a reservation
    "brain/prediction_reliability.py": OPEN,  # hides results through the trial seal, which is off
    "brain/replay_score.py": OPEN,  # run through cli.py
    "brain/trial_journal.py": OPEN,  # hides results through the trial seal, which is off
    "brain/walk_forward.py": OPEN,  # wf-protocol-v1, but takes any dates: the owner decides before a reservation
    "cli.py": OPEN,  # the app's own commands: train, backtest, brain replay-score, brain learn
    "ml/asof.py": OPEN,  # a model must not learn from reserved days
    "ml/predict.py": OPEN,
    "ml/train.py": OPEN,  # a model must not learn from reserved days
    "services/backtest.py": OPEN,
    "services/brain_observatory/baselines.py": OPEN,
    "services/brain_observatory/fills.py": OPEN,
    "services/experiments/scorer.py": OPEN,
    "shadow_lanes/final_results.py": OPEN,
    "shadow_lanes/lane_freeze.py": OPEN,
    "shadow_lanes/lane_review.py": OPEN,
    "shadow_lanes/lane_service.py": OPEN,
    "simulation/forward.py": OPEN,
    "simulation/forward_store.py": OPEN,
    "simulation/runner.py": OPEN,
    "workers/jobs.py": OPEN,
    "brain/card_trainers.py": PART,  # wraps the signed trainers; its command only writes model cards
    "brain/modules/m05_memory/cases.py": PART,
    "brain/replay_scoring.py": PART,
    "ml/__init__.py": PART,
    "services/brain_observatory/comparisons.py": PART,
    "services/experiments/rules.py": PART,
    "api/v1/endpoints/billing.py": NONE,  # its `simulate` is a made-up payment
    "brain/eligibility_report.py": NONE,  # counts only
    "brain/horizon_judge.py": NONE,  # decides on a day; sees no result
    "brain/market_mode_history.py": NONE,
    "brain/modules/m08_decide/module.py": NONE,  # decides on a day; sees no result
    "brain/stock_split.py": NONE,
    "ml/backup_manifest.py": NONE,
    "ml/exclusion_report.py": NONE,
    "scripts/analysis/forward_replay_synthetic.py": NONE,
    "scripts/analysis/m3_sizing_simulation.py": NONE,
    "scripts/approve_trial_change.py": NONE,
    "scripts/arm_row_counts_report.py": NONE,
    "scripts/assistant_evaluation_report.py": NONE,
    "scripts/audit_session_days.py": NONE,
    "scripts/check_alembic_drift.py": NONE,
    "scripts/check_migrations.py": NONE,
    "scripts/check_money_coverage.py": NONE,
    "scripts/check_rollback_safe.py": NONE,
    "scripts/e6_role_check.py": NONE,
    "scripts/feature_availability_report.py": NONE,
    "scripts/final_hash_sheet.py": NONE,
    "scripts/groww_probe.py": NONE,
    "scripts/load_test_349.py": NONE,
    "scripts/migration_drill.py": NONE,
    "scripts/model_basis_backtest.py": NONE,
    "scripts/obs_scale_test.py": NONE,
    "scripts/razorpay_create_test_plan.py": NONE,
    "scripts/registry_dead_paths.py": NONE,
    "scripts/rehearse_p0_migration.py": NONE,
    "scripts/research/m8_window_check.py": NONE,
    "scripts/update_openapi_snapshot.py": NONE,
    "services/billing/fake.py": NONE,  # its `simulate` is a made-up payment
    "services/identity/admin.py": NONE,
    "services/price_change_detector.py": NONE,
    "services/trial_seal.py": NONE,  # hides results
    "shadow_lanes/lane_universe.py": NONE,
}

# Functions that turn prices into the result of an idea, or a day into a training answer.
RESULT_FUNCTIONS = {
    "accuracy_at_horizon",
    "barrier_outcome_at_horizon",
    "barrier_outcomes",
    "build_cases",
    "evaluate_pending_predictions",
    "evaluate_pending_signals",
    "forward_return_at_horizon",
    "grade_if_enabled",
    "grade_pending",
    "horizon_report",
    "judge_horizons",
    "learning_report",
    "rebuild_from_reader",
    "run_learning",
    "score_pending",
    "score_pending_from_reader",
    "simulate",
    "simulate_path",
    "label_end_dates",
    "label_frame",
    "load_bars",
    "outcome_for",
    "outcomes_for",
    "outcomes_prod",
    "outcomes_ten",
    "run_backtest",
    "score_trade",
    "simulate_trade",
    "strict_for",
    "strict_score",
    "train_model",
}
STORED_RESULTS_ARE_HIDDEN = False  # V3-B-02 slice 4 sets this
GUARDS = {"require_not_reserved", "start_look"}


def _names(text: str) -> set[str]:
    """Every name a file uses, defines or imports. Comments and plain text do not count."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Name):
            found.add(node.id)
        elif isinstance(node, ast.Attribute):
            found.add(node.attr)
        elif isinstance(node, ast.ImportFrom):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            found.add(node.name)
    return found


def _is_program(text: str) -> bool:
    return any(
        isinstance(n, ast.Compare)
        and isinstance(n.left, ast.Name)
        and n.left.id == "__name__"
        and any(isinstance(c, ast.Constant) and c.value == "__main__" for c in n.comparators)
        for n in ast.walk(ast.parse(text))
    )


def _needs_a_decision(text: str) -> bool:
    return _is_program(text) or bool(_names(text) & RESULT_FUNCTIONS)


def _files() -> dict[str, str]:
    paths = [*SRC.rglob("*.py"), *(BACKEND / "scripts").rglob("*.py")]
    return {
        (p.relative_to(SRC) if SRC in p.parents else p.relative_to(BACKEND)).as_posix(): p.read_text("utf-8")
        for p in paths
    }


def test_every_program_that_reads_results_is_on_the_list():
    found = {name for name, text in _files().items() if _needs_a_decision(text)}
    assert sorted(found - set(PROGRAMS)) == [], "decide what each new program is, and add it to PROGRAMS"
    assert sorted(set(PROGRAMS) - found) == [], "these are gone or read no results any more"


@pytest.mark.parametrize(
    "text, expected",
    [
        ("from x import outcomes_for", True),
        ("import x\nx.strict_score(1)", True),
        ("if __name__ == '__main__':\n    pass", True),
        ("# outcomes_for\n'strict_score'", False),
    ],
)
def test_a_new_program_would_be_noticed(text, expected):
    assert _needs_a_decision(text) is expected


def test_those_marked_as_asking_do_ask_and_no_other_does():
    files = _files()
    asking = {n for n, t in files.items() if _names(t) & GUARDS} - {
        "ml/reserved_dates.py",
        "ml/signed_run.py",
    }
    assert asking == {n for n, kind in PROGRAMS.items() if kind == ASKS}


def test_no_real_day_is_reserved_while_a_program_does_not_ask():
    left = sorted(n for n, kind in PROGRAMS.items() if kind == OPEN)
    record = BACKEND.parent / rd.RECORD
    reserved = record.exists() and '"RESERVED"' in record.read_text("utf-8")
    ready = not left and STORED_RESULTS_ARE_HIDDEN
    assert ready or not reserved, (
        f"results of reserved days would still be shown, by stored results or: {left}"
    )


def test_github_runs_this_file_when_only_the_record_changes():
    spec = importlib.util.spec_from_file_location("ci_scope", BACKEND.parent / ".github/scripts/ci_scope.py")
    ci_scope = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ci_scope)
    chosen = json.dumps(ci_scope.plan([rd.RECORD], BACKEND.parent))
    assert "test_outcome_programs.py" in chosen and "test_reserved_dates.py" in chosen


# ------------------------------------------------------------------------------------------------ they really stop

DAYS = ["--from", "2032-01-05", "--to", "2032-03-31"]
CALLS = {
    "bad_market": (bad_market, ["--upto", "2032-03-31"]),
    "cost_stress window": (cost_stress, ["--wf-from", "2032-01-05", "--wf-to", "2032-03-31"]),
    "cost_stress stored": (cost_stress, ["--replay", "{replay}"]),
    "horizon_grid": (horizon_grid, ["--cutoff", "2031-12-01", *DAYS]),
    "module_ablation": (module_ablation, ["--asof-model", "m", *DAYS]),
    "ranking_diagnostics": (ranking_diagnostics, DAYS),
    "scoreboard s1": (scoreboard, ["s1", *DAYS]),
    "scoreboard s2": (scoreboard, ["s2", *DAYS]),
    "wait_check": (wait_check, ["--judged", "{judged}", "--upto", "2032-03-31"]),
}
TRAINS = {
    "module_ablation",
    "bad_market",
    "cost_stress window",
    "horizon_grid",
    "ranking_diagnostics",
    "scoreboard s1",
}


def test_every_asking_program_is_tried_below():
    assert {f"brain/{name.split()[0]}.py" for name in CALLS} == {n for n, k in PROGRAMS.items() if k == ASKS}


@pytest.mark.parametrize("name", CALLS)
def test_it_asks_before_it_opens_the_database_and_stops_on_a_refusal(name, monkeypatch, tmp_path):
    asked = []

    def refuse(first, last, *, horizon_days, **_):
        asked.append((first, last, horizon_days))
        raise rd.ReservedRefusedError("made-up reserved day")

    def no_database(*_, **__):
        raise AssertionError("the database was opened before the guard was asked")

    monkeypatch.setattr(rd, "require_not_reserved", refuse)
    monkeypatch.setattr(session, "SessionLocal", no_database)
    (tmp_path / "replay.json").write_text(
        json.dumps({"ideas": [{"day": d, "symbol": "X", "score": 1} for d in ("2032-01-05", "2032-03-31")]})
    )
    monkeypatch.setattr(
        wait_check,
        "load_judged",
        lambda _: [wait_check_row(date(2032, 1, 5)), wait_check_row(date(2032, 3, 1))],
    )
    module, argv = CALLS[name]
    argv = [a.format(replay=tmp_path / "replay.json", judged="unused") for a in argv]
    with pytest.raises(rd.ReservedRefusedError):
        module.main(argv)
    [(first, last, horizon)] = asked
    assert last == date(2032, 3, 31)
    # A program that trains, or recalls past cases, reads all history before its window; the others start where they are told.
    assert first == (date.min if name in TRAINS else date(2032, 1, 5))
    assert horizon == (0 if name in ("bad_market", "module_ablation", "wait_check") else 15)


def test_the_grid_also_counts_the_days_its_models_learn_from(monkeypatch):
    asked = []

    def refuse(first, last, **_):
        asked.append(last)
        raise rd.ReservedRefusedError("made-up reserved day")

    monkeypatch.setattr(rd, "require_not_reserved", refuse)
    with pytest.raises(rd.ReservedRefusedError):
        horizon_grid.main(["--cutoff", "2032-06-30", *DAYS])
    assert asked == [date(2032, 6, 30)]


def wait_check_row(day: date):
    from types import SimpleNamespace

    return SimpleNamespace(day=day, symbol="X")
