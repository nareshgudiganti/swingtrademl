# ruff: noqa: E501, F811  (long plain-English test text; pytest fixtures imported by name)
"""#379 acceptance line 4: the Paper Observatory filters (policy, setup, capital, start offset, validation) and the
run selector's horizon. Read only, owner only, one rule (`simulation.cohorts.filter_specs`)."""

from __future__ import annotations

from test_p0_end_to_end import world  # noqa: F401 - fixture
from test_paper_observatory_api import BASE, OWNER, stored  # noqa: F401 - fixture
from test_simulation_store import sim  # noqa: F401 - fixture


def _get(stored, **params):
    run_id = stored["run_id"]
    return stored["client"].get(f"{BASE}/runs/{run_id}", params=params, headers=OWNER)


def _unfiltered(stored):
    return _get(stored).json()


def test_with_no_filter_the_answer_is_the_unfiltered_one(stored):
    body = _unfiltered(stored)
    assert body["filter"] is None and len(body["portfolios"]) == 7  # 6 compared plus the validation portfolio
    assert [g["portfolios"] for g in body["groups"]] == [2, 2, 2]


def test_a_policy_filter_keeps_only_that_policy_and_every_figure_follows(stored):
    body = _get(stored, policy="momentum").json()
    assert {p["policy"] for p in body["portfolios"]} == {"momentum"} and len(body["portfolios"]) == 2
    assert body["filter"] == {"applied": {"policy": "momentum"}, "matched": 2, "of": 7}
    counts = {g["policy"]: g["portfolios"] for g in body["groups"]}
    assert counts == {"momentum": 2, "model_only": 0, "brain_filtered": 0}
    assert (
        body["validation_excluded"] == []
    )  # the validation portfolio is its own category, not in this answer


def test_capital_setup_and_a_combination_narrow_further(stored):
    full = {p["id"]: p for p in _unfiltered(stored)["portfolios"]}
    small = _get(stored, balance_inr=10_000).json()
    assert {p["balance_inr"] for p in small["portfolios"]} == {10_000} and len(small["portfolios"]) == 3
    setup = next(p["setup_key"] for p in full.values() if p["counts_in_comparison"])
    by_setup = _get(stored, setup=setup).json()
    assert {p["setup_key"] for p in by_setup["portfolios"]} == {setup} and len(by_setup["portfolios"]) == 3
    both = _get(stored, policy="model_only", balance_inr=10_000).json()
    assert len(both["portfolios"]) == 1 and both["filter"]["matched"] == 1


def test_a_start_offset_of_zero_is_a_real_filter_not_no_filter(stored):
    zero = _get(stored, start_offset=0).json()
    assert (
        zero["filter"]["applied"] == {"start_offset": 0} and len(zero["portfolios"]) == 6
    )  # validation left out
    assert all(p["counts_in_comparison"] for p in zero["portfolios"])
    assert _get(stored, start_offset=2).json()["portfolios"] == []


def test_validation_is_its_own_category_and_never_mixed_in(stored):
    only = _get(stored, validation="true").json()
    assert len(only["portfolios"]) == 1 and not only["portfolios"][0]["counts_in_comparison"]
    assert [g["portfolios"] for g in only["groups"]] == [0, 0, 0]  # in no comparison figure
    compared = _get(stored, policy="brain_filtered").json()
    assert all(p["counts_in_comparison"] for p in compared["portfolios"])


def test_a_filtered_row_is_the_same_row_as_the_unfiltered_one(stored):
    full = {p["id"]: p for p in _unfiltered(stored)["portfolios"]}
    for p in _get(stored, policy="model_only").json()["portfolios"]:
        assert p == full[p["id"]]  # filtering never changes a figure, only which rows are shown


def test_a_bad_policy_is_refused_and_the_page_stays_owner_only(stored):
    assert _get(stored, policy="everything").status_code == 422
    client, run_id = stored["client"], stored["run_id"]
    assert client.get(f"{BASE}/runs/{run_id}?policy=momentum").status_code in (401, 403)
    assert client.get(f"{BASE}/runs?horizon_days=5").status_code in (401, 403)


def test_the_run_selector_filters_by_horizon(stored):
    client = stored["client"]
    five = client.get(f"{BASE}/runs", params={"horizon_days": 5}, headers=OWNER).json()["runs"]
    assert [r["id"] for r in five] == [stored["run_id"]]
    assert client.get(f"{BASE}/runs", params={"horizon_days": 10}, headers=OWNER).json()["runs"] == []
    assert len(client.get(f"{BASE}/runs", headers=OWNER).json()["runs"]) == 1  # no filter: all runs
    assert client.get(f"{BASE}/runs", params={"horizon_days": 7}, headers=OWNER).status_code == 422
