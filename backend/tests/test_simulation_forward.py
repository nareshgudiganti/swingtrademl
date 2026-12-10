"""Daily forward observation (#284). The readers and the Brain are replaced by fixed inputs; the ledger, the
store and the new tables are real (test database, rolled back)."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import column, delete, func, select

from swing_trade_ml.core.market_session import next_trading_day
from swing_trade_ml.db.models import SimCheck, SimDay, SimForwardRun, SimInput, SimRun
from swing_trade_ml.db.models.identity import Security
from swing_trade_ml.simulation import brain_group as bg
from swing_trade_ml.simulation import forward
from swing_trade_ml.simulation import forward_store as fs
from swing_trade_ml.simulation.identity import Policy
from swing_trade_ml.simulation.ledger import Bar, Candidate, run_portfolio
from swing_trade_ml.simulation.predictions import ModelInfo
from swing_trade_ml.simulation.rules import TradingRules

IST = ZoneInfo("Asia/Kolkata")
SESSIONS = ["2026-09-23", "2026-09-24", "2026-09-25"]
MODEL = ModelInfo(
    id=1,
    name="m",
    version="v1",
    role="prod",
    prediction_horizon_days=5,
    train_end=date(2025, 10, 10),
)
RUN = "fwd-test"


def _evening(session: str) -> datetime:
    return datetime.fromisoformat(f"{session}T23:00:00").replace(tzinfo=IST)


def _picks(sid: int) -> list[Candidate]:
    return [Candidate(sid, "AAA", 1.0, sector="it", rule_ref="momentum-20d-top5:v1")]


@pytest.fixture()
def world(db_session, monkeypatch):
    """One stock, a flat-then-rising price, one momentum pick a day. `world["prices"]` can be edited."""
    security = Security(status="active")
    db_session.add(security)
    db_session.flush()
    sid = security.id
    prices = {SESSIONS[0]: 100.0, SESSIONS[1]: 101.0, SESSIONS[2]: 103.0}

    no_scores: set[str] = set()

    def read_bars(db, universe, session):
        price = prices.get(session)
        return {} if price is None else {sid: Bar(price, price, price, price)}

    def read_decisions(db, info, universe, session, provenance):
        scores = {} if session in no_scores else {sid: 1.0}
        return scores, _picks(sid), [], {sid: "AAA"}

    def run_brain(db, session, stepper, scores, symbols, info, context):
        return bg.BrainDay(session=session, banner="NORMAL")

    monkeypatch.setattr(forward, "_read_bars", read_bars)
    monkeypatch.setattr(forward, "_read_decisions", read_decisions)
    monkeypatch.setattr(forward, "_read_mode", lambda db, session: ("NORMAL", "recorded"))
    monkeypatch.setattr(forward, "_run_brain", run_brain)
    monkeypatch.setattr("swing_trade_ml.simulation.predictions.resolve_model", lambda db, ref: MODEL)
    # the persisted model_id has no ml_models row in this world
    monkeypatch.setattr(
        "swing_trade_ml.simulation.store.RunMeta.identity",
        lambda self: ("brain-plan:v1", 5, 15, None, "m", "v1", self.model.role, None, "forward"),
    )
    monkeypatch.setattr(forward, "_recently_scored", lambda db, info, declared, start: {sid})
    forward.start(
        db_session,
        run_key=RUN,
        model="m@v1",
        universe=[sid],
        start_session=date.fromisoformat(SESSIONS[0]),
        setups=["setup-19"],
    )
    return {"db": db_session, "sid": sid, "prices": prices, "no_scores": no_scores}


def _count(db, model) -> int:
    return db.scalar(select(func.count()).select_from(model))


def _momentum_days(db) -> list[tuple]:
    from swing_trade_ml.db.models import SimPortfolio

    rows = db.execute(
        select(SimDay.session_date, SimDay.cash, SimDay.equity)
        .join(SimPortfolio, SimPortfolio.id == SimDay.portfolio_id)
        .where(SimPortfolio.policy == Policy.MOMENTUM.value)
        .order_by(SimDay.session_date)
    )
    return [(d.isoformat(), cash, equity) for d, cash, equity in rows]


def _process_all(db):
    return [forward.process_day(db, RUN, s, now=_evening(s)) for s in SESSIONS]


def test_day_by_day_equals_one_historical_run(world):
    db, sid = world["db"], world["sid"]
    results = _process_all(db)
    assert [r.status for r in results] == ["complete"] * 3

    spec = next(s for s in forward.specs_for(["setup-19"]) if s.policy is Policy.MOMENTUM)
    bars = {sid: {s: Bar(p, p, p, p) for s, p in world["prices"].items()}}
    decisions = {s: _picks(sid) for s in SESSIONS}
    expected = run_portfolio(spec, SESSIONS, bars, decisions, TradingRules.brain_plan())
    stored = _momentum_days(db)
    assert [d for d, _, _ in stored] == [r.session for r in expected.records]
    assert [c for _, c, _ in stored] == pytest.approx([r.cash for r in expected.records], abs=0.01)
    assert [e for _, _, e in stored] == pytest.approx([r.equity for r in expected.records], abs=0.01)
    assert sum(len(r.fills) for r in expected.records) == 1
    assert db.scalar(select(SimRun.run_kind).where(SimRun.run_key == RUN)) == "forward"


def test_a_second_run_of_a_day_adds_nothing(world):
    db = world["db"]
    _process_all(db)
    before = (_count(db, SimDay), _count(db, SimInput), _count(db, SimCheck))
    again = forward.process_day(db, RUN, SESSIONS[2], now=_evening(SESSIONS[2]))
    assert again.status == "complete"
    assert (_count(db, SimDay), _count(db, SimInput), _count(db, SimCheck)) == before


def test_a_corrected_price_does_not_change_a_stored_day(world):
    db = world["db"]
    forward.process_day(db, RUN, SESSIONS[0], now=_evening(SESSIONS[0]))
    forward.process_day(db, RUN, SESSIONS[1], now=_evening(SESSIONS[1]))
    stored = _momentum_days(db)
    world["prices"][SESSIONS[1]] = 150.0
    forward.process_day(db, RUN, SESSIONS[2], now=_evening(SESSIONS[2]))
    assert _momentum_days(db)[:2] == stored


def test_missing_prices_are_incomplete_and_nothing_is_stored(world):
    db = world["db"]
    del world["prices"][SESSIONS[0]]
    result = forward.process_day(db, RUN, SESSIONS[0], now=_evening(SESSIONS[0]))
    assert (result.status, result.reason) == ("incomplete", "prices for only 0 of 1 stocks")
    assert _count(db, SimDay) == 0
    assert _count(db, SimInput) == 0
    with pytest.raises(forward.ForwardError, match="oldest first"):
        forward.process_day(db, RUN, SESSIONS[1], now=_evening(SESSIONS[1]))


def test_a_brain_failure_is_recorded_and_nothing_is_decided_for_it(world, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("brain down")

    monkeypatch.setattr(forward, "_run_brain", broken)
    db = world["db"]
    result = forward.process_day(db, RUN, SESSIONS[0], now=_evening(SESSIONS[1]))
    assert result.status == "late"
    assert "brain_ran" in result.failed_checks
    assert set(fs.load_decisions(db, RUN)) == {Policy.MOMENTUM.value}


def test_a_day_processed_later_is_late(world):
    db = world["db"]
    later = _evening(SESSIONS[0]) + timedelta(days=1)
    assert forward.process_day(db, RUN, SESSIONS[0], now=later).status == "late"


def test_a_day_that_has_not_closed_is_refused(world):
    morning = datetime.fromisoformat(f"{SESSIONS[0]}T10:00:00").replace(tzinfo=IST)
    with pytest.raises(forward.ForwardError, match="not closed"):
        forward.process_day(world["db"], RUN, SESSIONS[0], now=morning)
    assert next_trading_day(date.fromisoformat(SESSIONS[2])) > date.fromisoformat(SESSIONS[2])


def test_the_job_is_not_registered_unless_switched_on(monkeypatch):
    from swing_trade_ml.services import paper_forward_job

    added = []

    class Target:
        def add_job(self, *args, **kwargs):
            added.append(kwargs["id"])

    monkeypatch.delenv("PAPER_FORWARD_ENABLED", raising=False)
    assert paper_forward_job.register(Target()) is False
    monkeypatch.setenv("PAPER_FORWARD_ENABLED", "true")
    assert paper_forward_job.register(Target()) is True
    assert added == ["paper_forward_daily"]


# ------------------------------------------------------------------------------------------ the owner's page


def test_today_journal_and_checks_read_the_stored_rows(world):
    from swing_trade_ml.services import paper_forward_view as view

    db = world["db"]
    _process_all(db)

    today = view.today(db, RUN)
    assert today["observation_day"] == 3 and today["provisional"] is True
    assert today["figures_as_of"] == SESSIONS[-1] and today["late_days"] == 0
    assert [g["policy"] for g in today["groups"]] == ["momentum", "model_only", "brain_filtered"]
    momentum = [r for r in today["portfolios"] if r["policy"] == "momentum" and r["counts_in_comparison"]]
    last = {d[0]: d for d in _momentum_days(db)}
    assert momentum and last
    assert today["groups"][0]["total_return"] == pytest.approx(
        sum(r["equity"] / r["balance_inr"] - 1 for r in momentum) / len(momentum)
    )
    assert today["benchmark"]["available"] is False  # no index candles in this world: said, not filled
    assert today["unreviewed_days"] == SESSIONS
    assert today["evidence"] == {"genuine_complete": 3, "genuine_incomplete": 0, "reconstructed": 0}
    assert today["plan"]["version"] == "brain-plan:v1" and today["pending_days"][0] > SESSIONS[-1]
    assert today["failed_checks"] == [] and today["split_warnings"] == []

    days = view.journal(db, RUN)["days"]
    assert [d["date"] for d in days] == SESSIONS[::-1]
    day = view.journal_day(db, RUN, date.fromisoformat(SESSIONS[1]))
    assert day["status"] == "complete" and day["opened"] and day["decisions"]
    assert len(view.checks(db, RUN)["checks"]) == 3 * len(day["checks"])


def test_today_says_not_started_when_the_run_record_has_no_start_session(world):
    from swing_trade_ml.services import paper_forward_view as view

    db = world["db"]
    run = db.get(SimForwardRun, RUN)
    run.config = {k: v for k, v in fs.get_config(db, RUN).items() if k != "start_session"}
    db.flush()
    got = view.today(db, RUN)
    assert got["state"] == "not_started" and got["observation_day"] == 0 and got["start_session"] is None
    assert got["portfolios"] == [] and got["run_key"] == RUN


def test_the_owner_review_is_saved_and_an_unknown_day_is_refused(world, monkeypatch):
    from swing_trade_ml.services import paper_forward_view as view
    from swing_trade_ml.services import paper_review
    from swing_trade_ml.services.paper_observatory import NotFoundError

    db = world["db"]
    _process_all(db)
    monkeypatch.setattr(db, "commit", db.flush)
    first = date.fromisoformat(SESSIONS[0])
    paper_review.save(db, RUN, first, "issue", "model scores missing", "#284")
    paper_review.save(db, RUN, first, "reviewed", "fine", "")
    assert view.journal_day(db, RUN, first)["review"] == {
        "status": "reviewed",
        "comment": "fine",
        "issue_ref": "",
    }
    assert view.today(db, RUN)["unreviewed_days"] == SESSIONS[1:]
    with pytest.raises(NotFoundError):
        paper_review.save(db, RUN, date(2026, 1, 5), "reviewed", "", "")


# ------------------------------------------------------------------------------------- the day's extra checks

EXTRA = {"no_duplicate_rows", "fills_traced", "portfolios_separate", "prices_fresh"}


def test_a_clean_day_stores_and_passes_the_extra_checks(world):
    db = world["db"]
    _process_all(db)
    rows = db.scalars(select(SimCheck).where(SimCheck.name.in_(EXTRA))).all()
    assert {r.name for r in rows} == EXTRA and len(rows) == len(EXTRA) * len(SESSIONS)
    assert [(r.name, r.actual) for r in rows if not r.passed] == []


def test_prices_copied_from_the_previous_day_are_flagged(world):
    world["prices"][SESSIONS[1]] = world["prices"][SESSIONS[0]]
    results = _process_all(world["db"])
    assert "prices_fresh" in results[1].failed_checks
    assert "prices_fresh" not in results[2].failed_checks


def test_the_ledger_checks_catch_a_broken_ledger(world):
    from dataclasses import replace

    db, sid = world["db"], world["sid"]
    _process_all(db)
    decisions = fs.load_decisions(db, RUN)
    spec = next(s for s in forward.specs_for(forward.DEFAULT_SETUPS) if s.policy is Policy.MOMENTUM)
    ledger = run_portfolio(
        spec, SESSIONS, fs.load_bars(db, RUN), decisions["momentum"], TradingRules.brain_plan()
    )
    good = {spec.persona_key: ledger}
    policies = {spec.persona_key: "momentum"}
    assert forward._duplicate_rows(good) == []
    assert forward._untraced_fills(good, policies, decisions, SESSIONS) == []
    assert forward._unowned_shares(good) == []

    assert forward._untraced_fills(good, policies, {}, SESSIONS)  # no stored decision behind the buy
    doubled = {spec.persona_key: replace(ledger, records=(*ledger.records, ledger.records[-1]))}
    assert forward._duplicate_rows(doubled)
    last = ledger.records[-1]
    mark = replace(last.positions[0], security_id=sid + 1)
    foreign = replace(last, positions=(*last.positions, mark))
    assert forward._unowned_shares(
        {spec.persona_key: replace(ledger, records=(*ledger.records[:-1], foreign))}
    )


# --------------------------------------------------------------------------------------- review findings


def test_a_failed_attempt_never_overwrites_a_finished_day(world, monkeypatch):
    db = world["db"]
    monkeypatch.setattr(db, "commit", db.flush)
    monkeypatch.setattr(db, "rollback", lambda: None)
    real = forward.process_day

    def finished_elsewhere_then_fails(db, run_key, session, *, now=None):
        real(db, run_key, session, now=now)
        raise RuntimeError("lost the race")

    monkeypatch.setattr(forward, "process_day", finished_elsewhere_then_fails)
    forward.run_pending(db, now=_evening(SESSIONS[0]))
    assert fs.job_days(db, RUN)[SESSIONS[0]].status == "complete"


def test_missing_scores_on_the_day_stay_genuine_but_are_marked_incomplete(world):
    db = world["db"]
    world["no_scores"].update(SESSIONS[:2])
    on_time = forward.process_day(db, RUN, SESSIONS[0], now=_evening(SESSIONS[0]))
    assert on_time.status == "complete" and "model_scores_present" in on_time.failed_checks
    assert fs.job_days(db, RUN)[SESSIONS[0]].data["inputs_complete"] is False
    later = forward.process_day(db, RUN, SESSIONS[1], now=_evening(SESSIONS[2]))
    assert later.status == "late"  # reconstructed: never genuine evidence
    full = forward.process_day(db, RUN, SESSIONS[2], now=_evening(SESSIONS[2]))
    assert full.status == "complete" and fs.job_days(db, RUN)[SESSIONS[2]].data["inputs_complete"] is True


def test_declared_stocks_stay_visible_but_only_scored_ones_are_eligible(world, monkeypatch):
    from swing_trade_ml.services import paper_forward_view as view

    db = world["db"]
    other = Security(status="active")
    db.add(other)
    db.flush()
    monkeypatch.setattr(forward, "_recently_scored", lambda db, info, declared, start: {world["sid"]})
    config = forward.start(
        db,
        run_key="fwd-two",
        model="m@v1",
        universe=[world["sid"], other.id],
        start_session=date.fromisoformat(SESSIONS[0]),
        setups=["setup-19"],
    )
    assert config["universe"] == [world["sid"]]  # the one fixed eligible list every portfolio uses
    assert set(config["declared"]) == {str(world["sid"]), str(other.id)}
    assert list(config["not_eligible"]) == [str(other.id)] and config["not_eligible"][str(other.id)]
    with pytest.raises(forward.ForwardError, match="declared"):
        forward.start(
            db,
            run_key="fwd-bad",
            model="m@v1",
            universe=[world["sid"]],
            eligible=[other.id],
            start_session=date.fromisoformat(SESSIONS[0]),
            setups=["setup-19"],
        )
    forward.process_day(db, RUN, SESSIONS[0], now=_evening(SESSIONS[0]))
    cover = view.today(db, RUN)["coverage"]
    assert cover["declared"] == 1 and cover["eligible"] == 1 and cover["eligible_coverage"] == 1.0
    world["no_scores"].add(SESSIONS[1])
    forward.process_day(db, RUN, SESSIONS[1], now=_evening(SESSIONS[1]))
    data = fs.job_days(db, RUN)[SESSIONS[1]].data
    assert data["missing_scores"] == ["AAA"] and data["stocks"] == 1  # a missing score is never dropped


def test_which_missing_prices_stop_a_day():
    universe, today = (1, 2, 3), {1: None, 2: None}
    assert forward._price_gap(universe, today, needed=set(), late=False)  # wait: it may still arrive
    assert forward._price_gap(universe, today, needed={3}, late=True)  # held or picked: never without it
    assert forward._price_gap(tuple(range(20)), dict.fromkeys(range(19)), needed=set(), late=True) == ""


def test_the_rules_and_model_role_are_fixed_at_the_start(world, monkeypatch):
    db = world["db"]
    config = fs.get_config(db, RUN)
    assert config["rules"]["version"] == TradingRules.brain_plan().version and "role_at_start" in config
    forward.process_day(db, RUN, SESSIONS[0], now=_evening(SESSIONS[0]))
    monkeypatch.setattr("swing_trade_ml.core.config.settings.STOP_LOSS_COOLDOWN_DAYS", 30)
    monkeypatch.setattr(
        "swing_trade_ml.simulation.predictions.resolve_model", lambda db, ref: replace(MODEL, role="final")
    )
    assert forward.process_day(db, RUN, SESSIONS[1], now=_evening(SESSIONS[1])).status == "complete"


def test_a_split_warning_stays_after_its_day(world):
    from swing_trade_ml.services import paper_forward_view as view

    db = world["db"]
    world["prices"][SESSIONS[2]] = 40.0
    world["prices"][SESSIONS[1]] = 101.0
    _process_all(db)
    today = view.today(db, RUN)
    assert [w["date"] for w in today["split_warnings"]] == [SESSIONS[2]]
    assert any(p["split_affected"] for p in today["portfolios"])
    assert today["groups"][0]["split_affected"] is True


def test_the_market_day_change_is_blank_without_the_previous_price():
    from swing_trade_ml.services import paper_forward_view as view

    stamp = datetime.fromisoformat
    days = [date.fromisoformat(s) for s in SESSIONS]

    class Index:
        def t(self, name):
            cols = ("tradingsymbol", "instrument_id", "interval", "ts")
            return SimpleNamespace(c=SimpleNamespace(**{c: column(c) for c in cols}))

        def of(self, name, *where):
            if name == "instruments":
                return [{"id": 1}]
            return [
                {"ts": stamp(f"{d}T00:00:00+05:30"), "open": 100.0, "close": c}
                for d, c in ((SESSIONS[0], 100.0), (SESSIONS[2], 110.0))
            ]

    out = view._benchmark(Index(), days[0], days)
    assert out["day_return"] is None and out["total_return"] == pytest.approx(0.1)


# ---------------------------------------------------------------------------------- second review findings


def test_a_few_scores_are_not_enough_on_the_day():
    assert forward._enough_scores(9, 10) and not forward._enough_scores(8, 10)
    assert not forward._enough_scores(0, 1)


def test_a_brain_error_on_the_day_is_retried_not_finished(world, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("statement timeout")

    monkeypatch.setattr(forward, "_run_brain", broken)
    with pytest.raises(forward.ForwardError, match="Brain"):
        forward.process_day(world["db"], RUN, SESSIONS[0], now=_evening(SESSIONS[0]))


def test_a_run_key_used_by_a_stored_run_is_refused(world):
    db = world["db"]
    forward.process_day(db, RUN, SESSIONS[0], now=_evening(SESSIONS[0]))
    db.execute(delete(SimForwardRun))  # only the stored simulation run keeps the name now
    db.expire_all()
    with pytest.raises(forward.ForwardError, match="already used"):
        forward.start(
            db,
            run_key=RUN,
            model="m@v1",
            universe=[world["sid"]],
            start_session=date.fromisoformat(SESSIONS[0]),
            setups=["setup-19"],
        )


def test_monitoring_goes_on_after_the_planned_days_until_stopped(world, monkeypatch):
    from swing_trade_ml.services import paper_forward_view as view

    db = world["db"]
    monkeypatch.setattr(db, "commit", db.flush)
    db.get(SimForwardRun, RUN).config = {**fs.get_config(db, RUN), "planned_sessions": 2}
    db.flush()
    assert (
        len(forward.run_pending(db, now=_evening(SESSIONS[2]))) == 3
    )  # the formal window is 2; all 3 are kept
    assert fs.active_runs(db) == [RUN]
    today = view.today(db, RUN)
    assert today["evaluation_complete"] is True and today["observation_day"] == 3
    forward.stop(db, RUN)
    assert fs.active_runs(db) == []
    with pytest.raises(forward.ForwardError):
        forward.stop(db, "no-such-run")


def test_every_forward_read_answers_for_a_run_record_with_no_start_session(world):
    from swing_trade_ml.services import paper_forward_positions as fp
    from swing_trade_ml.services import paper_forward_view as view

    db = world["db"]
    run = db.get(SimForwardRun, RUN)
    run.config = {k: v for k, v in fs.get_config(db, RUN).items() if k != "start_session"}
    db.flush()
    assert view.journal(db, RUN)["days"] == []
    assert view.checks(db, RUN)["checks"] == []
    assert fp.positions(db, RUN)["positions"] == []
    with pytest.raises(Exception) as caught:
        view.journal_day(db, RUN, date.fromisoformat(SESSIONS[0]))
    assert type(caught.value).__name__ == "NotFoundError"
    with pytest.raises(Exception) as caught:
        fp.position_history(db, RUN, "momentum", world["sid"])
    assert type(caught.value).__name__ == "NotFoundError"
