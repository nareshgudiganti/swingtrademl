# ruff: noqa: E501, F811  (long plain-English test text; pytest fixtures imported by name)
"""E-d: the Paper Observatory run list labels each run's time-stop rule (the same labels as the forward page)."""

from __future__ import annotations

from swing_trade_ml.services import paper_observatory as obs
from swing_trade_ml.services import paper_rule_labels as labels
from test_p0_end_to_end import world  # noqa: F401 - fixture
from test_paper_observatory_api import stored  # noqa: F401 - fixture
from test_simulation_store import sim  # noqa: F401 - fixture


def test_the_run_list_and_summary_label_each_runs_rule(stored):
    runs = obs.list_runs(stored["db"])["runs"]
    mine = next(r for r in runs if r["id"] == stored["run_id"])
    assert mine["time_stop"] == labels.sim_rule(mine["rule_version"], mine["holding_period_sessions"])
    assert mine["v1_time_stop"]["text"] == "30 calendar days (v1)"
