# ruff: noqa: E501 (plain-English text)
"""V2-M01-T07 decision D2 (owner, 24 Dec 2026): only a session with same-session universe coverage is validated
research; the rest is diagnostic only, visible and labelled. Fictional stocks only."""

from __future__ import annotations

import ast
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import event

from brain_m18_fixtures import decision, run
from research_validity_fixtures import cover, strategy_record, watchlist_record
from swing_trade_ml.brain import (
    bad_market,
    cost_stress,
    horizon_grid,
    module_ablation,
    pause_check,
    pit_replay,
    portfolio_sim,
    ranking_diagnostics,
    replay_score,
    scoreboard,
    trial_journal,
    validation,
    wait_check,
)
from swing_trade_ml.brain.replay_report import plain_summary
from swing_trade_ml.brain.replay_week import ReplayDayResult
from swing_trade_ml.core import market_session as ms
from swing_trade_ml.db.models.strategy_symbols import StrategySymbolSnapshot
from swing_trade_ml.services import research_validity as rv
from swing_trade_ml.services.brain_observatory import outcomes as observatory

IST = ZoneInfo("Asia/Kolkata")
# Mon to Wed, long before the sealed trial: GOOD is covered, BARE has no record of its own
BEFORE, GOOD, BARE = date(2020, 2, 28), date(2020, 3, 2), date(2020, 3, 3)


# --- the rule -----------------------------------------------------------------------------------


def test_same_session_records_are_validated(db_session):
    cover(db_session, GOOD)
    verdict = rv.research_validity(db_session, GOOD)
    assert verdict.validated and verdict.status == "validated" and verdict.reason == ""


@pytest.mark.parametrize(
    ("watch", "strategy", "said"),
    [
        (None, GOOD, "No watchlist was recorded on or before this day."),
        (BEFORE, GOOD, "the one of 2020-02-28 was carried forward"),
        (GOOD, None, "The strategy record had not started by this day."),
        (
            GOOD,
            BEFORE,
            "No strategy list was recorded on this day; the one of 2020-02-28 was carried forward.",
        ),
    ],
)
def test_a_missing_or_older_record_is_diagnostic_only(db_session, watch, strategy, said):
    if watch:
        watchlist_record(db_session, watch)
    if strategy:
        strategy_record(db_session, strategy)
    db_session.flush()
    verdict = rv.research_validity(db_session, GOOD)
    assert verdict.status == "diagnostic_only" and said in verdict.reason


def test_a_record_that_starts_later_never_validates_an_earlier_day(db_session):
    watchlist_record(db_session, GOOD)
    cover(db_session, BARE)
    assert "had not started" in rv.research_validity(db_session, GOOD).reason


def test_a_strategy_record_written_after_the_day_is_diagnostic_only(db_session):
    watchlist_record(db_session, GOOD)
    strategy_record(db_session, GOOD, written=BARE)
    db_session.flush()
    assert "written after the day itself" in rv.research_validity(db_session, GOOD).reason


def test_a_day_that_is_not_a_session_is_diagnostic_only(db_session):
    saturday = date(2020, 3, 7)
    cover(db_session, saturday)
    assert "Not a trading session" in rv.research_validity(db_session, saturday).reason


def test_the_summary_is_validated_only_when_every_day_is(db_session):
    cover(db_session, GOOD)
    assert rv.research_summary(db_session, [GOOD])["status"] == "validated"
    mixed = rv.research_summary(db_session, [GOOD, BARE])
    assert mixed["status"] == "diagnostic_only"
    assert mixed["validated_days"] == ["2020-03-02"] and list(mixed["diagnostic_days"]) == ["2020-03-03"]
    assert rv.research_summary(db_session, [])["status"] == "diagnostic_only"
    text = "\n".join(rv.plain_lines(mixed, whole=True))
    assert (
        "DIAGNOSTIC ONLY" in text
        and "2020-03-03 diagnostic only" in text
        and "can never be validated" in text
    )


def test_any_number_of_days_takes_two_selects_and_writes_nothing(db_session):
    cover(db_session, GOOD)
    seen: list[str] = []

    def spy(conn, cursor, statement, parameters, context, executemany):
        seen.append(statement.lstrip().split(None, 1)[0].upper())

    conn = db_session.get_bind()
    event.listen(conn, "before_cursor_execute", spy)
    try:
        rv.validity_of(db_session, [GOOD + timedelta(days=n) for n in range(30)])
    finally:
        event.remove(conn, "before_cursor_execute", spy)
    assert seen == ["SELECT", "SELECT"]


def _names_the_rule(source: str) -> bool:
    """Whether code reaches `services/research_validity.py`, whichever way it is imported."""
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or "", *(a.name for a in node.names)]
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and " " not in node.value:
            names = [node.value]  # import_module("...")
        else:
            continue
        if any(n.split(".")[-1] == "research_validity" for n in names):
            return True
    return False


@pytest.mark.parametrize(
    "source",
    [
        "from swing_trade_ml.services.research_validity import validity_of",
        "from swing_trade_ml.services import research_validity",
        "from swing_trade_ml.services import engine, research_validity as r",
        "import swing_trade_ml.services.research_validity as r",
        "def f():\n    from . import research_validity",
        "from .research_validity import RULE",
        "import importlib\nimportlib.import_module('swing_trade_ml.services.research_validity')",
    ],
)
def test_the_guard_sees_every_way_to_import_the_rule(source):
    assert _names_the_rule(source)
    assert not _names_the_rule('"""See services/research_validity.py."""\nimport json')


def test_live_code_never_asks():
    """D2 must not change live scanning: only report code imports the rule."""
    src = Path(rv.__file__).resolve().parents[1]
    users = sorted(
        p.relative_to(src).as_posix()
        for p in src.rglob("*.py")
        if _names_the_rule(p.read_text(encoding="utf-8-sig"))
    )
    assert users == [
        "brain/bad_market.py",
        "brain/cost_stress.py",
        "brain/horizon_grid.py",
        "brain/module_ablation.py",
        "brain/pause_check.py",
        "brain/pit_replay.py",
        "brain/portfolio_sim.py",
        "brain/ranking_diagnostics.py",
        "brain/replay_report.py",  # plain words only
        "brain/replay_score.py",
        "brain/scoreboard.py",
        "brain/trial_journal.py",
        "brain/validation.py",
        "brain/wait_check.py",
        "cli.py",
        "services/brain_observatory/outcomes.py",
        "services/brain_observatory/verdicts.py",  # the status word only; no database
    ]


# --- replay-score -------------------------------------------------------------------------------


def _replay_run(db, run_id, day, symbol, *, outcome=None, outcome_return=None):
    run(db, run_id, day, live=False)
    d = decision(db, run_id, symbol, "TRADE")
    d.outcome, d.outcome_return = outcome, outcome_return
    db.flush()


def _score(db):
    def stub(db, **kw):
        return [
            SimpleNamespace(day=d, run_id=i, banner="NORMAL", counts={}, universe_size=1)
            for d, i in ((GOOD, "rv-good"), (BARE, "rv-bare"))
        ]

    return replay_score.run_replay_score(
        db, start=GOOD, end=BARE, upto=date(2020, 4, 30), replay=stub, draws=3
    )


def test_replay_score_counts_validated_sessions_only_and_labels_the_rest(db_session):
    _replay_run(db_session, "rv-good", GOOD, "RVA")
    _replay_run(db_session, "rv-bare", BARE, "RVB")
    cover(db_session, GOOD, symbols=("RVA",))
    report = _score(db_session)

    assert report["track_a"]["ideas"] == 1 and report["track_b"]["ideas"] == 1
    assert report["baselines"]["all_eligible"]["ideas"] == 1
    assert report["diagnostic_only"]["track_a"]["ideas"] == 1
    by = {i["symbol"]: i for i in report["ideas"]}
    assert by["RVA"]["research_status"] == "validated" and by["RVA"]["research_reason"] is None
    assert by["RVB"]["research_status"] == "diagnostic_only" and by["RVB"]["research_reason"]
    assert report["research"]["status"] == "diagnostic_only"
    text = plain_summary(report)
    assert "DIAGNOSTIC ONLY" in text and "2020-03-03 diagnostic only" in text


# --- validate-week ------------------------------------------------------------------------------


def test_validate_week_totals_only_validated_days(db_session):
    _replay_run(db_session, "rv-good", GOOD, "RVA")
    run(db_session, "rv-bare", BARE, live=False)
    decision(db_session, "rv-bare", "RVB", "WAIT")
    cover(db_session, GOOD, symbols=("RVA",))
    results = [
        ReplayDayResult(day=GOOD, run_id="rv-good", banner="NORMAL", counts={"TRADE": 1}, universe_size=1),
        ReplayDayResult(
            day=BARE, run_id="rv-bare", banner="NO_NEW_TRADES", counts={"WAIT": 1}, universe_size=1
        ),
    ]
    report = validation.build_report(
        db_session, results, book="paper", start=GOOD, end=BARE, compare_snapshot=None
    )
    data = json.loads(json.dumps(report.to_dict(), default=str))
    assert data["validated_days"] == ["2020-03-02"] and list(data["diagnostic_days"]) == ["2020-03-03"]
    assert [d["research_status"] for d in data["days"]] == ["validated", "diagnostic_only"]
    text = validation.plain_summary(report)
    assert "Words given on validated days: TRADE=1." in text
    assert "DIAGNOSTIC ONLY, not counted: 1 day(s), words WAIT=1" in text
    assert "said NO NEW TRADES" not in text  # that banner was on the diagnostic day


# --- journal, rules-only, S2, Observatory backtest ------------------------------------------------


def _two_replays(db):
    _replay_run(db, "rv-good", GOOD, "RVA", outcome="target", outcome_return=0.08)
    _replay_run(db, "rv-bare", BARE, "RVB", outcome="stop", outcome_return=-0.04)
    cover(db, GOOD, symbols=("RVA",))


def test_a_replay_journal_counts_validated_sessions_only(db_session):
    _two_replays(db_session)
    j = trial_journal.journal_for(db_session, GOOD, BARE, replays=True)
    assert j["sessions"] == 1 and [d["day"] for d in j["days"]] == ["2020-03-02"]
    assert [d["day"] for d in j["diagnostic_only"]["days"]] == ["2020-03-03"]
    text = trial_journal.plain_report(j)
    assert "2020-03-03 diagnostic only" in text and "## Diagnostic only sessions" in text


def test_a_replay_journal_with_nothing_validated_still_shows_the_sessions(db_session, tmp_path):
    _replay_run(db_session, "rv-bare", BARE, "RVB")
    j = trial_journal.journal_for(db_session, BARE, BARE, replays=True)
    assert j["sessions"] == 0 and j["diagnostic_only"]["sessions"] == 1
    assert "2020-03-03: TRADE 1" in trial_journal.plain_report(j)
    md, _ = trial_journal.write_journal(j, tmp_path)
    assert md.name == "trial_journal_2020-03-03_2020-03-03.md"


def test_the_live_journal_is_untouched(db_session):
    run(db_session, "rv-live", BARE)  # live, no universe record at all
    decision(db_session, "rv-live", "RVB", "TRADE")
    j = trial_journal.journal_for(db_session, BARE, BARE)
    assert j["sessions"] == 1 and "research" not in j and "diagnostic_only" not in j


def test_rules_only_replays_use_validated_sessions_only(db_session):
    _two_replays(db_session)
    inp = portfolio_sim.rules_only_inputs(db_session, GOOD, BARE, replays=True)
    assert sorted(inp["eligible"]) == [GOOD] and [p.symbol for p in inp["picks"]] == ["RVA"]
    assert list(inp["research"]["diagnostic_days"]) == ["2020-03-03"]
    assert "research" not in portfolio_sim.rules_only_inputs(db_session, GOOD, BARE)
    out = portfolio_sim.run_rules_only_comparison(
        db_session, start=BARE, end=BARE, capitals=[100_000], replays=True
    )
    assert out["accounts"] == [] and out["decision_days"] == 0
    assert "2020-03-03 diagnostic only" in portfolio_sim.rules_only_report(out)


def test_s2_leaves_diagnostic_replays_out_of_the_numbers(db_session):
    _two_replays(db_session)
    r = scoreboard.s2_report(scoreboard.collect_s2(db_session, GOOD, BARE))
    assert r["groups"]["approved"]["signals"] == 1
    assert r["diagnostic_only"]["counts"] == {"approved": 1}
    assert list(r["diagnostic_only"]["days"]) == ["2020-03-03"]
    assert "2020-03-03" in scoreboard.plain_report_s2(r, (GOOD, BARE))


def test_s2_a_later_diagnostic_replay_never_hides_the_live_run(db_session):
    run(db_session, "rv-live", BARE, hh=12)
    decision(db_session, "rv-live", "RVLIVE", "TRADE")
    run(db_session, "rv-bare", BARE, live=False, hh=18)
    decision(db_session, "rv-bare", "RVB", "TRADE")
    ideas = scoreboard.collect_s2(db_session, BARE, BARE)
    assert [(i["symbol"], i["diagnostic_reason"]) for i in ideas] == [("RVLIVE", None)]


def test_observatory_backtest_counts_validated_replays_only(db_session):
    _two_replays(db_session)
    back = observatory.build(db_session, GOOD, BARE, "backtest")
    assert back["stored_grades"]["count"] == 1 and back["stored_grades"]["by_outcome"] == {"target": 1}
    assert back["diagnostic_only"]["stored_grades"]["by_outcome"] == {"stop": 1}
    assert list(back["diagnostic_only"]["days"]) == ["2020-03-03"]
    assert "diagnostic_only" not in observatory.build(db_session, GOOD, BARE, "practice")


# --- experiment reports -------------------------------------------------------------------------


def test_cost_stress_scores_only_validated_stored_ideas(db_session, tmp_path):
    cover(db_session, GOOD)
    stored = tmp_path / "replay.json"
    stored.write_text(
        json.dumps(
            {
                "ideas": [{"day": d.isoformat(), "symbol": "RVA"} for d in (GOOD, BARE)],
                "research": {"stocks_checked": True, "validated_days": [GOOD.isoformat()]},
            }
        ),
        encoding="utf-8",
    )
    result = cost_stress.run(db_session, wf_from=None, wf_to=None, replay_path=stored)
    assert result["ideas"]["ideas"] == 1
    assert result["research"]["diagnostic_ideas"] == 1
    assert "2020-03-03 diagnostic only" in cost_stress.plain_report(result)


class _Scope:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self.db

    def __exit__(self, *a):
        return False


@pytest.mark.parametrize("module", [pit_replay, module_ablation])
def test_a_replay_experiment_is_labelled_as_a_whole(module, db_session, monkeypatch, tmp_path, capsys):
    """pit_replay and module_ablation run one account over all days: the whole result is labelled."""
    from swing_trade_ml import cli
    from swing_trade_ml.db import session
    from swing_trade_ml.ml import asof

    monkeypatch.setattr(session, "SessionLocal", lambda: _Scope(db_session))
    monkeypatch.setattr(cli, "_load_asof_model", lambda db, name: SimpleNamespace(name="m"))
    monkeypatch.setattr(asof, "asof_cutoff", lambda model: BEFORE)
    monkeypatch.setattr(module, "run", lambda db, **kw: {})
    monkeypatch.setattr(
        module, "plain_report", lambda r: "\n".join(rv.plain_lines(r["research"], whole=True))
    )
    args = ["--from", BARE.isoformat(), "--to", BARE.isoformat(), "--asof-model", "m", "--out", str(tmp_path)]
    assert module.main(args) == 0
    assert "DIAGNOSTIC ONLY" in capsys.readouterr().out


def _research():
    return {
        "status": "diagnostic_only",
        "rule": rv.RULE,
        "validated_days": [],
        "diagnostic_days": {"2020-03-03": "No watchlist was recorded on or before this day."},
    }


def test_the_experiment_reports_print_the_label():
    """Each report's own text, from the smallest result it accepts."""
    pit = {
        "protocol": "p",
        "decision_days": ["2020-03-03"],
        "account_days": ["2020-03-03", "2020-03-03", 1],
        "capital": 1.0,
        "asof_model": "m",
        "buy_level": 0.5,
        "slippage_bps": 5.0,
        "accounts": {},
        "research": _research(),
    }
    assert "DIAGNOSTIC ONLY" in pit_replay.plain_report(pit)
    abl = {
        "protocol": "p",
        "days": ["2020-03-03"],
        "asof_model": "m",
        "base": {"judged": 0, "liked": 0, "finished": 0, "avg_net": None},
        "without": {},
        "not_tested": {},
        "research": _research(),
    }
    assert "DIAGNOSTIC ONLY" in module_ablation.plain_report(abl)
    wc = wait_check.run([], {})
    wc["research"] = _research()
    assert "DIAGNOSTIC ONLY" in wait_check.plain_report(wc)
    assert ms.is_trading_day(BARE)


def test_replay_week_command_labels_each_diagnostic_day(db_session, monkeypatch, capsys):
    from contextlib import contextmanager

    from swing_trade_ml import cli
    from swing_trade_ml.brain import replay_week

    _replay_run(db_session, "rv-good", GOOD, "RVA")
    _replay_run(db_session, "rv-bare", BARE, "RVB")
    cover(db_session, GOOD, symbols=("RVA",))
    rows = [
        ReplayDayResult(day=d, run_id=i, banner="NORMAL", counts={}, universe_size=1)
        for d, i in ((GOOD, "rv-good"), (BARE, "rv-bare"))
    ]
    monkeypatch.setattr(replay_week, "run_replay_week", lambda db, **kw: rows)

    @contextmanager
    def fake_scope():
        yield db_session

    monkeypatch.setattr("swing_trade_ml.db.session.session_scope", fake_scope)
    args = cli.build_parser().parse_args(
        ["brain", "replay-week", "--from", "2020-03-02", "--to", "2020-03-03"]
    )
    assert cli.cmd_brain(args) == 0
    lines = {x.split()[0]: x for x in capsys.readouterr().out.splitlines() if x.startswith("  2020")}
    assert "diagnostic only" not in lines["2020-03-02"] and "diagnostic only" in lines["2020-03-03"]


# --- every other report over past days ------------------------------------------------------------


def test_a_whole_label_over_a_long_history_names_the_range_not_every_day(db_session):
    days = rv.sessions_between("2020-03-02", "2020-03-31")
    research = rv.research_summary(db_session, days)
    lines = rv.plain_lines(research, whole=True)
    assert len(research["diagnostic_days"]) == len(days) > rv.MAX_LISTED_DAYS
    assert len(lines) == 2 and "DIAGNOSTIC ONLY" in lines[0]
    assert f"{len(days)} day(s) from 2020-03-02 to 2020-03-31" in lines[1]
    assert len(rv.plain_lines(research)) == 1 + len(days)  # a split report still lists each day


def test_sessions_between_leaves_out_days_without_trading():
    assert rv.sessions_between(date(2020, 3, 6), "2020-03-09") == [date(2020, 3, 6), date(2020, 3, 9)]


def test_replay_score_counts_the_version_1_days_it_leaves_out(db_session, monkeypatch):
    _replay_run(db_session, "rv-good", GOOD, "RVA")
    _replay_run(db_session, "rv-bare", BARE, "RVB")
    cover(db_session, GOOD, symbols=("RVA",))
    monkeypatch.setattr(replay_score, "v1_buys", lambda db, start, end: {GOOD: ["RVA"], BARE: ["RVB"]})
    report = _score(db_session)

    assert list(report["research"]["v1_diagnostic_days"]) == ["2020-03-03"]
    assert report["baselines"]["v1"]["ideas"] == 1
    assert "Version 1 buys on 1 diagnostic only day(s) are left out" in plain_summary(report)


@pytest.mark.parametrize(
    ("module", "argv"),
    [
        (horizon_grid, ["--cutoff", "2020-02-28", "--from", "2020-03-02", "--to", "2020-03-03"]),
        (ranking_diagnostics, ["--from", "2020-03-02", "--to", "2020-03-03"]),
        (bad_market, []),
        (pause_check, []),
        (scoreboard, ["s1", "--from", "2020-03-02", "--to", "2020-03-03"]),
    ],
    ids=["horizon_grid", "ranking_diagnostics", "bad_market", "pause_check", "scoreboard_s1"],
)
def test_a_history_tool_asks_about_its_own_days(module, argv, db_session, monkeypatch, tmp_path):
    """Each command hands the days it used to the rule and keeps the answer with its result."""
    from swing_trade_ml.db import session

    window = {"from": GOOD.isoformat(), "to": BARE.isoformat()}
    written = {}
    monkeypatch.setattr(session, "SessionLocal", lambda: _Scope(db_session))

    def keep(result, *a, **kw):
        written.update(result.get("meta", result))
        report = tmp_path / "r.md"
        report.write_text("x", encoding="utf-8")
        return report, report

    if module is scoreboard:
        monkeypatch.setattr(module, "collect_s1", lambda db, first, last: (None, {}))
        monkeypatch.setattr(module, "scoreboard", lambda df: {})
        monkeypatch.setattr(module, "plain_report_s1", lambda r, meta: "")
        monkeypatch.setattr(module, "write", keep)
    else:
        name = {horizon_grid: "run_grid", ranking_diagnostics: "run_diagnostics"}.get(module, "run")
        fake = {"windows": [{"report": window}], "decision_days": [window["from"], window["to"], 2]}
        monkeypatch.setattr(module, name, lambda db, **kw: dict(fake))
        monkeypatch.setattr(module, "write_report", keep)
        monkeypatch.setattr(module, "plain_report", lambda r: "")
        if module is pause_check:
            monkeypatch.setattr(module, "readings", lambda r: {})
            argv = ["--out", str(tmp_path)]
    assert module.main(argv) == 0
    assert written["research"]["status"] == "diagnostic_only"
    assert list(written["research"]["diagnostic_days"]) == ["2020-03-02", "2020-03-03"]


def test_the_history_reports_print_the_label():
    research = _research()
    assert "DIAGNOSTIC ONLY" in "\n".join(rv.plain_lines(research, whole=True))
    grid = {"start": "a", "end": "b", "cutoff": "c", "stocks": 0, "days": 0, "top_k": 5, "rows": []}
    assert "DIAGNOSTIC ONLY" in horizon_grid.plain_report({**grid, "research": research})
    bad = {"protocol": "p", "stocks": 0, "data_to": "d", "windows": []}
    assert "DIAGNOSTIC ONLY" in bad_market.plain_report({**bad, "research": research})
    stressed = {"protocol": "p", "harshest": "h", "top_k": 5, "walk_forward_research": research}
    stressed["walk_forward_window"] = {"from": "a", "to": "b"}
    row = {"model": {"ideas": 0, "avg_net": None}, "every_stock": {"avg_net": None}}
    row |= {"model_edge_per_day": None, "model_edge_low": None, "economic": "n/a"}
    stressed["walk_forward"] = {"h": row}
    assert "DIAGNOSTIC ONLY" in cost_stress.plain_report(stressed)


def test_cost_stress_labels_its_walk_forward_part(db_session, monkeypatch):
    monkeypatch.setattr(cost_stress, "stress_walk_forward", lambda db, **kw: {})
    result = cost_stress.run(db_session, wf_from=GOOD, wf_to=BARE, replay_path=None)
    assert result["walk_forward_research"]["status"] == "diagnostic_only"
    assert list(result["walk_forward_research"]["diagnostic_days"]) == ["2020-03-02", "2020-03-03"]


def test_the_backtest_command_says_its_result_is_diagnostic(db_session, monkeypatch, capsys):
    from contextlib import contextmanager

    from swing_trade_ml import cli
    from swing_trade_ml.services import backtest

    names = ["total_return_pct", "total_trades", "win_rate", "profit_factor", "expectancy", "total_charges"]
    stats = dict.fromkeys([*names, "max_drawdown_pct", "sharpe_ratio", "sortino_ratio"], 0)
    result = SimpleNamespace(
        stats=stats, starting_capital=1.0, ending_value=1.0, equity_curve=[{"date": BARE.isoformat()}]
    )
    monkeypatch.setattr(backtest, "run_backtest", lambda db, **kw: result)

    @contextmanager
    def fake_scope():
        yield db_session

    monkeypatch.setattr("swing_trade_ml.db.session.session_scope", fake_scope)
    args = cli.build_parser().parse_args(
        ["backtest", "--strategy", "sma_crossover", "--symbols", "RVA", "--start", "2020-03-02"]
    )
    assert cli.cmd_backtest(args) == 0
    out = capsys.readouterr().out
    assert "DIAGNOSTIC ONLY" in out and "2020-03-03 diagnostic only" in out


def test_every_shown_test_verdict_says_it_is_diagnostic_only():
    from swing_trade_ml.services.brain_observatory import verdicts

    claims = verdicts.evaluate(verdicts.load_registry())
    shown = [c for c in claims if c["protocol_id"]]
    assert shown and all(c["research_status"] == "diagnostic_only" for c in shown)
    assert all(c["independence_note"].startswith("Diagnostic only, not validated research") for c in shown)
    assert all(c["research_status"] is None for c in claims if not c["protocol_id"])


# --- live paths -----------------------------------------------------------------------------------


def test_live_scan_and_nightly_run_never_ask_and_coverage_changes_nothing(db_session, monkeypatch):
    """The nightly brain run and the strategy scan give the same answer with and without coverage, and
    neither calls the rule."""
    from swing_trade_ml.brain import service
    from swing_trade_ml.services import engine

    def refuse(*a, **kw):
        raise AssertionError("a live path asked whether the day is validated research")

    monkeypatch.setattr(rv, "validity_of", refuse)
    monkeypatch.setattr(rv, "runs_validity", refuse)

    def once():
        _, run_id = service.run_brain(db_session, kind="nightly", symbols=["RVLIVE"])
        words = [(d.symbol, d.word) for d in service.decisions_for(db_session, run_id)]
        scan = engine.run_all_active(db_session)
        return words, (scan.instruments_evaluated, scan.buys, scan.exits, scan.errors)

    before = once()
    cover(db_session, ms.expected_latest_trading_day(datetime.now(IST)))
    assert once() == before
    assert before[0]  # the run did decide something


# --- which stocks a run looked at (review finding, 26 Dec 2026) -------------------------------------


def _active(db, symbol, token):
    from brain_m18_fixtures import instrument

    return instrument(db, symbol, token)


@pytest.mark.parametrize(
    ("looked_at", "said"),
    [
        (["RVA", "RVB"], ""),
        (["rva", "RVB"], ""),
        (["RVA"], "1 stock(s) on that day's recorded list were not looked at."),
        (["RVA", "RVB", "RVX"], "1 stock(s) looked at were not on that day's recorded list."),
        ([], "2 stock(s) on that day's recorded list were not looked at."),
    ],
)
def test_the_stocks_must_be_that_days_recorded_list(db_session, looked_at, said):
    _active(db_session, "RVA", 996001)
    _active(db_session, "RVB", 996002)
    cover(db_session, GOOD, symbols=("RVA", "RVB"))
    verdict = rv.validity_of(db_session, [GOOD], stocks={GOOD: looked_at})[GOOD]
    assert verdict.reason == said and verdict.validated is (said == "")


def test_a_recorded_stock_that_is_no_longer_active_is_not_held_against_a_run(db_session):
    _active(db_session, "RVA", 996001)
    _active(db_session, "RVB", 996002).is_active = False
    cover(db_session, GOOD, symbols=("RVA", "RVB"))
    assert rv.validity_of(db_session, [GOOD], stocks={GOOD: ["RVA"]})[GOOD].validated
    assert rv.validity_of(db_session, [GOOD], stocks={GOOD: ["RVA", "RVB"]})[GOOD].validated


def test_a_day_whose_stocks_were_not_given_is_diagnostic_only(db_session):
    cover(db_session, GOOD)
    verdict = rv.validity_of(db_session, [GOOD], stocks={})[GOOD]
    assert not verdict.validated and rv.UNKNOWN_STOCKS in verdict.reason


def test_a_run_that_looked_at_no_stock_is_diagnostic_only(db_session):
    cover(db_session, GOOD)  # its one stock is not an active instrument, so nothing is "missing"
    assert not rv.validity_of(db_session, [GOOD], stocks={GOOD: []})[GOOD].validated


@pytest.mark.parametrize("why", [rv.HAND_PICKED, rv.TODAYS_WATCHLIST, rv.UNKNOWN_STOCKS])
def test_a_tool_that_does_not_use_the_recorded_list_is_never_validated(db_session, why):
    cover(db_session, GOOD, BARE)
    research = rv.research_summary(db_session, [GOOD, BARE], stocks=why)
    assert research["status"] == "diagnostic_only" and research["validated_days"] == []
    assert research["diagnostic_days"] == {"2020-03-02": why, "2020-03-03": why}
    assert "DIAGNOSTIC ONLY" in rv.plain_lines(research, whole=True)[0]


def test_checking_the_stocks_of_many_days_takes_five_selects(db_session):
    days = [GOOD, BARE]
    cover(db_session, *days, symbols=("RVA",))
    seen: list[str] = []

    def spy(conn, cursor, statement, parameters, context, executemany):
        seen.append(statement.lstrip().split(None, 1)[0].upper())

    conn = db_session.get_bind()
    event.listen(conn, "before_cursor_execute", spy)
    try:
        rv.validity_of(db_session, days, stocks={d: ["RVA"] for d in days})
    finally:
        event.remove(conn, "before_cursor_execute", spy)
    assert seen == ["SELECT"] * 5


@pytest.mark.parametrize(("extra", "said"), [(["--symbols", "RVA"], "HAND_PICKED"), ([], "TODAYS_WATCHLIST")])
def test_the_backtest_command_is_never_validated_research(db_session, monkeypatch, capsys, extra, said):
    """Every day is covered, yet the stocks are hand-picked or today's list."""
    from contextlib import contextmanager

    from swing_trade_ml import cli
    from swing_trade_ml.services import backtest

    cover(db_session, GOOD, BARE)
    names = ["total_return_pct", "total_trades", "win_rate", "profit_factor", "expectancy", "total_charges"]
    stats = dict.fromkeys([*names, "max_drawdown_pct", "sharpe_ratio", "sortino_ratio"], 0)
    curve = [{"date": d.isoformat()} for d in (GOOD, BARE)]
    result = SimpleNamespace(stats=stats, starting_capital=1.0, ending_value=1.0, equity_curve=curve)
    monkeypatch.setattr(backtest, "run_backtest", lambda db, **kw: result)

    @contextmanager
    def fake_scope():
        yield db_session

    monkeypatch.setattr("swing_trade_ml.db.session.session_scope", fake_scope)
    argv = ["backtest", "--strategy", "sma_crossover", "--start", "2020-03-02", *extra]
    assert cli.cmd_backtest(cli.build_parser().parse_args(argv)) == 0
    out = capsys.readouterr().out
    assert "DIAGNOSTIC ONLY" in out and getattr(rv, said) in out and "0 validated session(s)" in out


def _picked_replay(db, *, run_id="rv-picked", outcome=None):
    """GOOD is covered by a list of two stocks; the replay looked at one of them."""
    _active(db, "RVA", 996001)
    _active(db, "RVB", 996002)
    cover(db, GOOD, symbols=("RVA", "RVB"))
    _replay_run(db, run_id, GOOD, "RVA", outcome=outcome, outcome_return=0.08 if outcome else None)


def test_replay_score_on_hand_picked_stocks_counts_nothing(db_session):
    _picked_replay(db_session)

    def stub(db, **kw):
        return [SimpleNamespace(day=GOOD, run_id="rv-picked", banner="NORMAL", counts={}, universe_size=1)]

    report = replay_score.run_replay_score(
        db_session, start=GOOD, end=GOOD, upto=date(2020, 4, 30), replay=stub, draws=3, symbols=["RVA"]
    )
    assert report["track_a"]["ideas"] == 0 and report["diagnostic_only"]["track_a"]["ideas"] == 1
    assert report["research"]["status"] == "diagnostic_only" and report["research"]["stocks_checked"] is True
    assert "were not looked at" in report["ideas"][0]["research_reason"]


def test_a_stored_hand_picked_replay_is_diagnostic_wherever_it_is_read(db_session):
    _picked_replay(db_session, outcome="target")
    week = [
        ReplayDayResult(day=GOOD, run_id="rv-picked", banner="NORMAL", counts={"TRADE": 1}, universe_size=1)
    ]
    report = validation.build_report(
        db_session, week, book="paper", start=GOOD, end=GOOD, compare_snapshot=None
    )
    assert report.days[0].research_status == "diagnostic_only"
    assert trial_journal.journal_for(db_session, GOOD, GOOD, replays=True)["sessions"] == 0
    assert portfolio_sim.rules_only_inputs(db_session, GOOD, GOOD, replays=True)["picks"] == []
    s2 = scoreboard.s2_report(scoreboard.collect_s2(db_session, GOOD, GOOD))
    assert s2["groups"]["approved"]["signals"] == 0 and s2["diagnostic_only"]["counts"] == {"approved": 1}
    back = observatory.build(db_session, GOOD, GOOD, "backtest")
    assert back["stored_grades"]["count"] == 0
    assert back["diagnostic_only"]["stored_grades"]["count"] == 1


def test_s2_a_later_hand_picked_replay_never_hides_the_full_one(db_session):
    _picked_replay(db_session)
    run(db_session, "rv-full", GOOD, live=False, hh=12)
    decision(db_session, "rv-full", "RVA", "TRADE")
    decision(db_session, "rv-full", "RVB", "WAIT")
    ideas = scoreboard.collect_s2(db_session, GOOD, GOOD)
    assert sorted(i["symbol"] for i in ideas) == ["RVA", "RVB"]
    assert all(i["diagnostic_reason"] is None for i in ideas)


def test_cost_stress_needs_proof_of_the_stocks_in_a_stored_replay(db_session, tmp_path):
    cover(db_session, GOOD)
    stored = tmp_path / "replay.json"
    ideas = [{"day": GOOD.isoformat(), "symbol": "RVA"}]

    def counted(research):
        stored.write_text(json.dumps({"ideas": ideas, **research}), encoding="utf-8")
        return cost_stress.run(db_session, wf_from=None, wf_to=None, replay_path=stored)

    old = counted({})
    assert old["ideas"]["ideas"] == 0 and rv.UNKNOWN_STOCKS in str(old["research"]["diagnostic_days"])
    picked = counted({"research": {"stocks_checked": True, "diagnostic_days": {"2020-03-02": "Demo why."}}})
    assert picked["ideas"]["ideas"] == 0 and picked["research"]["status"] == "diagnostic_only"
    assert picked["research"]["diagnostic_days"] == {"2020-03-02": "Demo why."}
    silent = counted({"research": {"stocks_checked": True, "validated_days": [], "diagnostic_days": {}}})
    assert silent["ideas"]["ideas"] == 0  # a day the file never vouched for


def test_every_report_says_which_stocks_it_used():
    """A new report cannot forget: only tools that read each day's recorded list themselves may leave it out."""
    src = Path(rv.__file__).resolve().parents[1]
    silent = set()
    for path in [*sorted((src / "brain").glob("*.py")), src / "cli.py", *(src / "services").rglob("*.py")]:
        if path.name == "research_validity.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            name = getattr(getattr(node, "func", None), "id", None)
            asks = name in ("research_summary", "validity_of", "research_validity")
            if asks and not any(k.arg == "stocks" for k in node.keywords):
                silent.add(path.name)
    assert silent == {
        "pit_replay.py",  # brain_universe(db, as_of=day)
        "cost_stress.py",  # keeps the check already stored in the replay file (_stored_ideas_research)
        "replay_score.py",  # only version 1's live buys; the replay itself passes its stocks
    }


def test_s2_reasons_count_only_the_days_in_the_numbers():
    idea = {"symbol": "RVA", "score": 0.7, "score_source": "m", "status": "target", "ret": 0.01}
    blocked = {**idea, "word": "WATCH", "downgraded_from": "TRADE", "downgrade_reason": "risk check said no"}
    r = scoreboard.s2_report(
        [
            {**blocked, "day": GOOD},
            {**blocked, "day": BARE, "diagnostic_reason": "Demo why."},
            {**blocked, "day": scoreboard.trial_seal.SEALED_FROM},
        ]
    )
    assert r["reasons"] == [{"kind": "blocked", "reason": "risk check said no", "ideas": 1}]
    assert r["diagnostic_only"]["counts"] == {"blocked": 1} and r["sealed_days_counts_only"] == {"blocked": 1}
    text = scoreboard.plain_report_s2(r, (GOOD, BARE))
    assert "## Why ideas were blocked (days in the table only, counts only)" in text
    assert "- blocked: risk check said no - 1" in text


def test_a_real_full_replay_is_validated_and_a_hand_picked_one_is_not(db_session):
    from swing_trade_ml.brain.replay_week import run_replay_week

    _active(db_session, "RVA", 996001)
    _active(db_session, "RVB", 996002)
    cover(db_session, GOOD, symbols=("RVA", "RVB", "RVGONE"))  # RVGONE is not a known instrument
    (full,) = run_replay_week(db_session, start=GOOD, end=GOOD)
    (picked,) = run_replay_week(db_session, start=GOOD, end=GOOD, symbols=["rva"])
    verdicts = rv.runs_validity(db_session, {full.run_id: GOOD, picked.run_id: GOOD})
    assert full.universe_size == 2 and verdicts[full.run_id].validated
    assert verdicts[picked.run_id].reason == "1 stock(s) on that day's recorded list were not looked at."


# --- V3-A-13 ----------------------------------------------------------------------------------------


def test_the_walk_forward_account_says_it_is_diagnostic_only(db_session):
    """Its stocks are today's watchlist, so covered days do not make it validated."""
    cover(db_session, *rv.sessions_between(GOOD, date(2020, 3, 31)))
    result = portfolio_sim.run_portfolio_walk_forward(
        db_session,
        first_start=GOOD,
        last_end=date(2020, 3, 31),
        capitals=[100_000],
        train_fn=lambda *a: None,
        score_fn=lambda *a: {},
        draws=1,
    )
    research = result["research"]
    assert research["status"] == "diagnostic_only" and research["validated_days"] == []
    assert set(research["diagnostic_days"].values()) == {rv.TODAYS_WATCHLIST}
    assert min(research["diagnostic_days"]) == "2020-03-02"
    text = portfolio_sim.plain_report(result)
    assert "DIAGNOSTIC ONLY" in text
    old = {k: v for k, v in result.items() if k != "research"}
    assert "DIAGNOSTIC ONLY" not in portfolio_sim.plain_report(old)  # an old result prints as before


def test_recorded_stocks_that_are_inactive_today_are_counted_and_change_no_verdict(db_session):
    _active(db_session, "RVA", 996001)
    _active(db_session, "RVB", 996002).is_active = False
    cover(db_session, GOOD, symbols=("RVA", "RVB"))
    research = rv.research_summary(db_session, [GOOD], stocks={GOOD: ["RVA"]})
    assert research["status"] == "validated" and research["inactive_days"] == {"2020-03-02": 1}
    said = "- 2020-03-02: 1 recorded stock(s) are not active today, so they were not checked."
    assert said in rv.plain_lines(research) and said in rv.plain_lines(research, whole=True)
    full = rv.research_summary(db_session, [GOOD], stocks={GOOD: ["RVA", "RVB"]})
    assert full["status"] == "validated" and full["inactive_days"] == {}
    old = {k: v for k, v in research.items() if k != "inactive_days"}  # a stored report from before
    assert said not in rv.plain_lines(old)


def test_a_stored_run_counts_its_inactive_recorded_stocks(db_session):
    _active(db_session, "RVA", 996001)
    _active(db_session, "RVB", 996002).is_active = False
    _replay_run(db_session, "rv-good", GOOD, "RVA")
    cover(db_session, GOOD, symbols=("RVA", "RVB"))
    verdict = rv.runs_validity(db_session, {"rv-good": GOOD})["rv-good"]
    assert verdict.validated and verdict.inactive == 1


# Breaks of the rule that no test caught before (deliberate breaks, 2 Jan 2027) ---------------------------


@pytest.mark.parametrize(
    ("written", "validated"),
    [
        (datetime(2020, 3, 2, 0, 30, tzinfo=IST), True),  # still Sunday in UTC
        (datetime(2020, 3, 3, 0, 30, tzinfo=IST), False),  # still Monday in UTC
    ],
)
def test_the_strategy_record_is_dated_by_the_indian_clock(db_session, written, validated):
    watchlist_record(db_session, GOOD)
    db_session.add(StrategySymbolSnapshot(snapshot_date=GOOD, strategies=[], recorded_at=written))
    db_session.flush()
    db_session.expire_all()
    assert rv.research_validity(db_session, GOOD).validated is validated


def test_a_strategys_stocks_belong_to_the_recorded_list_however_they_are_spelled(db_session):
    _active(db_session, "RVA", 996001)
    _active(db_session, "RVB", 996002)
    watchlist_record(db_session, GOOD, "rva")
    lists = [{"id": 1, "name": "demo", "symbols": ["rvb"]}]
    at = datetime(2020, 3, 2, 17, 0, tzinfo=IST)
    db_session.add(StrategySymbolSnapshot(snapshot_date=GOOD, strategies=lists, recorded_at=at))
    db_session.flush()

    def reason(*stocks):
        return rv.validity_of(db_session, [GOOD], stocks={GOOD: stocks})[GOOD].reason

    assert reason("RVA", "RVB") == ""
    assert reason("RVA") == reason("RVB") == "1 stock(s) on that day's recorded list were not looked at."


def test_a_stock_the_run_only_held_was_not_looked_at(db_session):
    _picked_replay(db_session)
    decision(db_session, "rv-picked", "RVB", "HOLD").kind = "holding"
    db_session.flush()
    verdict = rv.runs_validity(db_session, {"rv-picked": GOOD})["rv-picked"]
    assert verdict.reason == "1 stock(s) on that day's recorded list were not looked at."


def test_the_pause_report_prints_the_label():
    """From its own stored result, which is older than the label."""
    from swing_trade_ml.core.config import REPO_ROOT

    stored = REPO_ROOT / "docs/brain/evidence/pause_check/pause_check.json"
    result = json.loads(stored.read_text(encoding="utf-8"))
    result.pop("research", None)
    assert "DIAGNOSTIC ONLY" not in pause_check.plain_report(result)
    assert "DIAGNOSTIC ONLY" in pause_check.plain_report({**result, "research": _research()})
