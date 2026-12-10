# ruff: noqa: E501, F811  (long plain-English test text; pytest fixtures imported by name)
"""E-d: every paper result says which time-stop rule it used, and which production rules the simulation leaves out.

Display only. The forward observation runs on the Brain's plan (15 sessions, `brain-plan:v1`); the app's own v1 paper
trades use a 30 CALENDAR day time stop. The two are never presented as one.
"""

from __future__ import annotations

from sqlalchemy import text

from swing_trade_ml.db.models.simulation import SimPortfolio
from swing_trade_ml.services import paper_forward_view as view
from swing_trade_ml.services import paper_rule_labels as labels
from swing_trade_ml.simulation.rules import ALWAYS_NOT_APPLIED, DEFINITIONS, RULE_5D, RULE_BRAIN_PLAN
from test_simulation_forward import RUN, _process_all, world  # noqa: F401 - fixture

# --- the pure labels ---------------------------------------------------------------------------------------


def test_the_brain_plan_reads_15_sessions_and_v1_reads_30_calendar_days():
    plan = labels.sim_rule(RULE_BRAIN_PLAN)
    assert plan["kind"] == "sessions" and plan["value"] == DEFINITIONS[RULE_BRAIN_PLAN][3] == 15
    assert plan["text"] == "15 sessions (brain-plan:v1)"
    v1 = labels.v1_rule()
    assert (v1["kind"], v1["value"], v1["text"]) == ("calendar_days", 30, "30 calendar days (v1)")


def test_the_two_rules_never_read_alike():
    assert labels.sim_rule(RULE_BRAIN_PLAN)["kind"] != labels.v1_rule()["kind"]
    assert labels.sim_rule(RULE_BRAIN_PLAN)["text"] != labels.v1_rule()["text"]


def test_a_stored_holding_period_wins_over_the_rule_table():
    assert labels.sim_rule(RULE_5D, holding_sessions=7)["text"] == f"7 sessions ({RULE_5D})"
    assert labels.sim_rule(RULE_5D)["value"] == DEFINITIONS[RULE_5D][3]


def test_an_unknown_rule_says_not_recorded_instead_of_guessing():
    out = labels.sim_rule(None)
    assert out["value"] is None and "not recorded" in out["text"]
    assert "not recorded" in labels.sim_rule("some-future-rule")["text"]


def test_one_rule_version_is_not_mixed_and_two_are():
    one = labels.rules_block(
        run_version=RULE_BRAIN_PLAN,
        holding_sessions=15,
        portfolio_versions=[RULE_BRAIN_PLAN, RULE_BRAIN_PLAN],
        not_applied=[],
    )
    assert one["mixed"] is False and one["versions"] == [RULE_BRAIN_PLAN]
    two = labels.rules_block(
        run_version=RULE_BRAIN_PLAN,
        holding_sessions=15,
        portfolio_versions=[RULE_BRAIN_PLAN, RULE_5D],
        not_applied=[],
    )
    assert two["mixed"] is True and two["versions"] == sorted([RULE_BRAIN_PLAN, RULE_5D])
    assert "never added together" in two["note"]


def test_the_not_applied_list_is_the_runs_own_or_else_the_three_rules_the_ledger_never_models():
    stored = labels.rules_block(
        run_version=RULE_BRAIN_PLAN,
        holding_sessions=15,
        portfolio_versions=[],
        not_applied=["b rule", "a rule", "a rule"],
    )
    assert stored["not_applied"] == ["a rule", "b rule"] and stored["not_applied_recorded"] is True
    fallback = labels.rules_block(
        run_version=RULE_BRAIN_PLAN, holding_sessions=15, portfolio_versions=[], not_applied=[]
    )
    assert fallback["not_applied"] == list(ALWAYS_NOT_APPLIED) and fallback["not_applied_recorded"] is False
    assert len(ALWAYS_NOT_APPLIED) == 3


def test_the_v1_time_stop_is_read_from_the_exit_policy_not_copied():
    from swing_trade_ml.services.exit_policy import DEFAULT_TIME_STOP_DAYS

    assert labels.v1_rule()["value"] == DEFAULT_TIME_STOP_DAYS


# --- the owner's pages -------------------------------------------------------------------------------------


def test_today_carries_the_rule_the_results_used(world):

    db = world["db"]
    _process_all(db)
    rules = view.today(db, RUN)["rules"]
    assert rules["this_run"]["rule_version"] == RULE_BRAIN_PLAN
    assert rules["this_run"]["text"] == "15 sessions (brain-plan:v1)"
    assert rules["v1"]["text"] == "30 calendar days (v1)"
    assert rules["mixed"] is False and rules["versions"] == [RULE_BRAIN_PLAN]
    assert rules["not_applied"], "the production rules left out are always listed"
    assert set(ALWAYS_NOT_APPLIED) <= set(rules["not_applied"]) or rules["not_applied_recorded"]


def test_today_warns_when_one_run_holds_two_rule_versions(world):
    db = world["db"]
    _process_all(db)
    other = db.query(SimPortfolio).first()
    other.rule_version = RULE_5D
    db.flush()
    rules = view.today(db, RUN)["rules"]
    assert rules["mixed"] is True and RULE_5D in rules["versions"]


def test_the_view_writes_nothing(world):

    db = world["db"]
    _process_all(db)
    before = db.execute(text("select count(*) from sim_not_applied")).scalar()
    view.today(db, RUN)
    assert db.execute(text("select count(*) from sim_not_applied")).scalar() == before
