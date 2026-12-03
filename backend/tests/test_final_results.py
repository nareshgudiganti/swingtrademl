"""#274 final results page: pure rendering from the h05 report shape and the outcome ledger shape."""

import json
from datetime import date, timedelta

from swing_trade_ml.brain.lanes import h05_report
from swing_trade_ml.shadow_lanes import final_results


def _row(day, sym, sel, net, hit):
    return {
        "signal_day": day,
        "symbol": sym,
        "group": "large",
        "status": "scored",
        "not_scored_reason": None,
        "score": 0.5,
        "score_production_path": None,
        "selected": sel,
        "repeat_blocked": False,
        "trained_on_symbol": True,
        "label_status": "evaluated",
        "label_hit": hit,
        "trade_status": "expiry",
        "net_return": net,
        "trade_status_stress": "expiry",
        "net_return_stress": net - 0.01,
        "ambiguous": False,
        "gap_fill": False,
        "trade_flags": [],
    }


def _report():
    rows = []
    for i in range(12):
        d = date(2026, 10, 1) + timedelta(days=i)
        for k in range(10):
            rows.append(_row(d, f"S{k}", k < 5, 0.02 if k < 5 else -0.005, 1 if k < 5 else 0))
    grp = h05_report.summarise_group(rows)
    grp |= {"days_with_shortfall": 0, "total_shortfall": 0}
    run = {
        "run_no": 1,
        "status": "closed",
        "start_day": "2026-10-01",
        "end_day": "2026-10-12",
        "days_recorded": 12,
        "sessions_in_window": 12,
        "days_missed": [],
        "missed_sessions": [],
        "groups": {"large": grp},
    }
    return {
        "protocol_code": "h05",
        "protocol_hash": "a" * 64,
        "protocol_accepted": False,
        "assumptions": ["x"],
        "runs": [run],
        "verdict": {"state": "not_calculated", "why": "none yet"},
    }


def _ledger():
    def pick(status, net, bench):
        return {
            "kind": "pick",
            "run_no": 1,
            "group": "large",
            "status": status,
            "net_return": net,
            "benchmark_return": bench,
            "excess_vs_benchmark": None if bench is None else net - bench,
        }

    return {
        "rows": [
            pick("completed", 0.02, 0.005),
            pick("completed", -0.01, None),
            pick("immature", None, None),
            {"kind": "session", "run_no": 1, "status": "missing"},
        ],
        "totals": [{"reconciles": True}],
        "events": [],
        "counts": {},
    }


def test_ledger_summary_separates_statuses_and_uses_only_rows_with_an_index_window():
    s = final_results.ledger_summary(_ledger())["groups"][(1, "large")]
    assert (s["picks"], s["completed"], s["immature"], s["missing"], s["blocked"]) == (3, 2, 1, 0, 0)
    assert s["n_with_nifty"] == 1
    assert abs(s["mean_excess_vs_nifty"] - 0.015) < 1e-12
    assert abs(s["mean_net"] - 0.005) < 1e-12


def test_render_shows_cases_baselines_and_no_verdict_when_not_calculated():
    text = final_results.render(_report(), _ledger())
    assert "model 2" in text and "every eligible stock" in text and "random five" in text
    assert "none yet" in text
    assert "completed 2 · immature 1" in text
    assert "momentum baseline is NOT" in text


def test_render_handles_empty_inputs_without_inventing_numbers():
    text = final_results.render({"runs": [], "verdict": {"state": "not_calculated"}}, {})
    assert "Frozen 5-day models" in text and "reconcile" in text


def test_cli_writes_the_page(tmp_path):
    (tmp_path / "r.json").write_text(json.dumps(_report()), "utf-8")
    (tmp_path / "l.json").write_text(json.dumps(_ledger()), "utf-8")
    out = tmp_path / "o.md"
    assert (
        final_results.main(
            ["--report", str(tmp_path / "r.json"), "--ledger", str(tmp_path / "l.json"), "--out", str(out)]
        )
        == 0
    )
    assert out.read_text("utf-8").startswith("# Frozen 5-day models")


def test_an_empty_ledger_never_reads_as_reconciled():
    from swing_trade_ml.shadow_lanes.final_results import ledger_summary

    assert ledger_summary({"rows": [], "totals": []})["all_totals_reconcile"] is False
    assert ledger_summary({"rows": []})["all_totals_reconcile"] is False


def test_an_open_run_is_labelled_interim_and_a_closed_one_final():
    from swing_trade_ml.shadow_lanes.final_results import render

    closed = _report()
    assert "final forward results" in render(closed, _ledger()).splitlines()[0]
    open_run = _report()
    open_run["runs"][0]["status"] = "active"
    first = render(open_run, _ledger()).splitlines()[0]
    assert "INTERIM" in first and "final" not in first


def test_an_assumption_is_never_labelled_twice():
    from swing_trade_ml.shadow_lanes.final_results import render

    rep = _report()
    rep["assumptions"] = ["ASSUMPTION: slippage from candles", "costs per side"]
    text = render(rep, _ledger())
    assert "ASSUMPTION: ASSUMPTION:" not in text
    assert "> ASSUMPTION: costs per side" in text
