# ruff: noqa: E501  (long plain-English test text)
"""#321 the runner: stored horizon records and stored candles -> the 99+1 cohort -> persisted rows, idempotently.

Uses the synthetic world of the end-to-end test (identity writer -> horizon records), plus synthetic daily candles in the
candles table, so the runner reads everything from the database. Every write rolls back with the test."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import func, select

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models import (
    Instrument,
    SimBlock,
    SimDay,
    SimExit,
    SimFill,
    SimMark,
    SimNotApplied,
    SimPortfolio,
    SimRun,
)
from swing_trade_ml.db.models.market import Candle
from swing_trade_ml.simulation import brain_group as bg
from swing_trade_ml.simulation import runner, source, store
from test_p0_end_to_end import MODEL_5D, MODEL_15D, SESSIONS, world  # noqa: F401 - `world` is a fixture
from test_simulation_brain_group import (
    _make_slow,
    market,  # noqa: F401 - `market` is a fixture
)

SIM_MODELS = (SimRun, SimPortfolio, SimNotApplied, SimDay, SimFill, SimExit, SimBlock, SimMark)
RUN = "runner-test"
FIRST_12 = SESSIONS[:12]


def _count(db) -> dict[str, int]:
    return {m.__tablename__: db.scalar(select(func.count()).select_from(m)) for m in SIM_MODELS}


@pytest.fixture()
def stored(world):  # noqa: F811
    """The world's prices written as daily candles (IST midnight), so the runner has to read them back."""
    db = world["db"]
    instruments = {
        i.tradingsymbol: i.id
        for i in db.scalars(select(Instrument).where(Instrument.tradingsymbol.like("P0%")))
    }
    for symbol, by_session in world["by_symbol"].items():
        for session, bar in by_session.items():
            db.add(
                Candle(
                    instrument_id=instruments[symbol],
                    interval="day",
                    ts=datetime.fromisoformat(session).replace(tzinfo=IST),
                    open=bar.open,
                    high=bar.high,
                    low=bar.low,
                    close=bar.close,
                    volume=1000,
                )
            )
    db.flush()
    # Momentum's declared universe: the six stocks, as security ids (never "whatever the models scored")
    return {**world, "universe": [sid for symbol, sid in world["ids"].items() if symbol != "P0ONLY"]}


def test_stored_records_and_candles_become_persisted_rows_that_trace_to_the_records(stored):
    db = stored["db"]
    report = runner.run_and_persist(
        db, run_key=RUN, sessions=SESSIONS, models=[MODEL_5D], momentum_universe=stored["universe"]
    )
    assert (report.portfolios, report.compared, report.validation) == (100, 99, 1)
    assert report.rule_version == "hz-rules-v1:5D" and report.fills > 0 and report.picks["model_only"] > 0
    counts = _count(db)
    assert counts["sim_portfolios"] == 100
    assert counts["sim_fills"] == report.fills and counts["sim_blocks"] == report.blocks
    rows = store.trace_fills(db, RUN)
    assert len(rows) == report.fills
    traced = [r for r in rows if r.policy != "momentum"]
    assert traced and all(
        r.record_security_id == r.security_id and r.record_horizon_days == 5 and r.record_decision == "TRADE"
        for r in traced
    )
    assert all(r.price > 0 for r in rows)  # prices were read back from the candle table, matched by security


def test_a_second_call_adds_nothing_and_a_longer_call_adds_only_the_new_days(stored):
    db = stored["db"]
    first = runner.run_and_persist(
        db, run_key=RUN, sessions=FIRST_12, models=[MODEL_5D], momentum_universe=stored["universe"]
    )
    before = _count(db)
    again = runner.run_and_persist(
        db, run_key=RUN, sessions=FIRST_12, models=[MODEL_5D], momentum_universe=stored["universe"]
    )
    assert again.rows_created == 0 and _count(db) == before and again.run_id == first.run_id
    longer = runner.run_and_persist(
        db, run_key=RUN, sessions=SESSIONS, models=[MODEL_5D], momentum_universe=stored["universe"]
    )
    assert longer.created.get("sim_portfolios", 0) == 0 and longer.created["sim_days"] > 0
    assert longer.existing["sim_days"] == before["sim_days"]
    assert _count(db)["sim_days"] == before["sim_days"] + longer.created["sim_days"]
    assert (
        runner.run_and_persist(
            db, run_key=RUN, sessions=SESSIONS, models=[MODEL_5D], momentum_universe=stored["universe"]
        ).rows_created
        == 0
    )


def test_10d_and_15d_records_are_ignored_by_a_5d_run(stored):
    db = stored["db"]
    runner.run_and_persist(
        db, run_key=RUN, sessions=SESSIONS, models=[MODEL_5D], momentum_universe=stored["universe"]
    )
    only_long = stored["only_long"]  # a stock with 10D and 15D records only, scored 0.95 every day
    for model in (SimFill, SimBlock, SimExit, SimMark):
        assert not db.scalar(select(func.count()).select_from(model).where(model.security_id == only_long))
    assert {r.record_horizon_days for r in store.trace_fills(db, RUN) if r.horizon_record_id} == {5}
    with pytest.raises(runner.RunnerError, match="research-only"):
        runner.run_and_persist(
            db,
            run_key="runner-15d",
            sessions=SESSIONS,
            models=[MODEL_15D],
            momentum_universe=stored["universe"],
            rule_version="hz-rules-v1/15D",
        )
    research = runner.run_and_persist(
        db,
        run_key="runner-15d",
        sessions=SESSIONS,
        models=[MODEL_15D],
        momentum_universe=stored["universe"],
        rule_version="hz-rules-v1:15D",
        allow_research=True,
    )
    assert research.rule_version == "hz-rules-v1:15D" and research.picks["model_only"] > 0
    assert db.scalar(select(SimRun.research_only).where(SimRun.run_key == "runner-15d")) is True


def test_zero_trade_accounts_are_present_with_a_row_every_day_and_reasons(stored):
    db = stored["db"]
    report = runner.run_and_persist(
        db, run_key=RUN, sessions=SESSIONS, models=[MODEL_5D], momentum_universe=stored["universe"]
    )
    assert (
        report.zero_trade_portfolios >= 12
    )  # at least the 10K and 25K setups under the two record-driven policies
    small = list(
        db.scalars(
            select(SimPortfolio).where(
                SimPortfolio.balance_inr.in_((10_000, 25_000)), SimPortfolio.policy == "model_only"
            )
        )
    )
    assert len(small) == 6
    for portfolio in small:
        assert (
            db.scalar(select(func.count()).select_from(SimFill).where(SimFill.portfolio_id == portfolio.id))
            == 0
        )
        assert (
            db.scalar(select(func.count()).select_from(SimDay).where(SimDay.portfolio_id == portfolio.id)) > 0
        )
        assert (
            db.scalar(select(func.count()).select_from(SimBlock).where(SimBlock.portfolio_id == portfolio.id))
            > 0
        )
    assert any("momentum" in note for note in report.notes)  # stated plainly: no ranking source yet


def test_unknown_rule_and_bad_sessions_are_refused_before_anything_is_written(stored):
    db = stored["db"]
    before = _count(db)
    with pytest.raises(runner.RunnerError, match="unknown rule"):
        runner.run_and_persist(
            db,
            run_key=RUN,
            sessions=SESSIONS,
            models=[MODEL_5D],
            momentum_universe=stored["universe"],
            rule_version="hz-rules-v9/5D",
        )
    for bad in (
        [],
        ["2026-12-05"],
        ["2026-12-02", "2026-12-01"],
        ["not-a-date"],
    ):  # empty, a Saturday, unsorted, junk
        with pytest.raises(runner.RunnerError):
            runner.run_and_persist(
                db, run_key=RUN, sessions=bad, models=[MODEL_5D], momentum_universe=stored["universe"]
            )
    assert _count(db) == before


# ------------------------------------------------------------------------------------------ the admin command


def test_the_command_refuses_a_database_that_is_not_a_test_database():
    runner.check_database("postgresql+psycopg://u@localhost:5433/swing_trade_ml_e2e_test")
    for url in (
        "postgresql+psycopg://u@localhost:5433/swing_trade_ml",
        "postgresql+psycopg://u@db.example.com/prod",
        "postgresql+psycopg://u@db.example.com/swing_trade_ml_test",  # a *_test name on a remote host
        "postgresql+psycopg://u@localhost/swing_trade_ml_test?host=db.example.com",  # a rerouting query
        "",
        None,
    ):
        with pytest.raises(runner.RunnerError):
            runner.check_database(url)
    runner.check_database(
        "postgresql+psycopg://u@localhost/swing_trade_ml", allow=True
    )  # the owner's explicit flag
    argv = [*CLI, "--run-key", "x", "--from", "2026-12-01", "--to", "2026-12-05"]
    assert runner.main(argv, database_url="postgresql+psycopg://u@localhost/swing_trade_ml") == 2


CLI = ["--model", MODEL_5D, "--momentum-universe", "P0E0,P0E1"]


def test_the_command_dry_run_reports_and_keeps_nothing(capsys, db_session, monkeypatch):
    seen = {}

    def fake_resolve(db, spec, on):
        from swing_trade_ml.services.identity.writer import create_security

        seen.update(spec=spec, on=on)
        # two securities made inside the command's own session: the dry run rolls them back with everything else
        ids = (create_security(db, name="CLI TEST A"), create_security(db, name="CLI TEST B"))
        db.flush()
        return tuple(sorted(ids))

    monkeypatch.setattr(runner, "resolve_universe", fake_resolve)
    code = runner.main(
        [*CLI, "--run-key", "cli-dry", "--from", "2026-12-01", "--to", "2026-12-04", "--dry-run"]
    )
    out = capsys.readouterr().out
    assert code == 0 and "dry run: nothing was kept" in out and "(99 compared, 1 validation)" in out
    assert seen == {"spec": "P0E0,P0E1", "on": date(2026, 12, 1)}  # resolved on the run's first session
    assert db_session.scalar(select(func.count()).select_from(SimRun).where(SimRun.run_key == "cli-dry")) == 0
    assert runner.main([*CLI, "--run-key", "x", "--from", "2026-12-05", "--to", "2026-12-01"]) == 2


# ------------------------------------------------------------------------------------------ the run names its model


def _challenger(db, symbol, score):
    from swing_trade_ml.brain.horizons import HorizonStore, ModelOutput, run_all_horizons
    from swing_trade_ml.services import horizon_records as hr
    from test_p0_end_to_end import ALL_DAYS, RECORDED

    for day in RECORDED:
        output = ModelOutput(
            model_name="challenger_h5",
            model_version="v9.1",
            forecast_horizon_sessions=5,
            role="final",
            symbol=symbol,
            input_session=day,
            input_close=100.0,
            score=score,
        )
        record = run_all_horizons(
            day, [output], ALL_DAYS, HorizonStore(), symbol=symbol, research_caller=True
        )[5]
        hr.save_for_symbol(db, record, scan_key=f"chal:{day}", run_ref=f"chal-{day}")
    db.flush()


def test_a_run_must_name_its_model_and_two_models_on_one_stock_refuse_the_run(stored):
    db = stored["db"]
    with pytest.raises(TypeError):
        runner.run_and_persist(db, run_key=RUN, sessions=SESSIONS)
    with pytest.raises(source.ModelNotNamedError):
        runner.run_and_persist(
            db, run_key=RUN, sessions=SESSIONS, models=[], momentum_universe=stored["universe"]
        )
    _challenger(db, "P0E0", 0.97)  # the main model also scores P0E0 on the same sessions
    before = _count(db)
    with pytest.raises(source.AmbiguousRecordsError, match="name one model"):
        runner.run_and_persist(
            db,
            run_key=RUN,
            sessions=SESSIONS,
            models=[MODEL_5D, "challenger_h5"],
            momentum_universe=stored["universe"],
        )
    assert _count(db) == before  # nothing was written
    report = runner.run_and_persist(
        db, run_key=RUN, sessions=SESSIONS, models=[MODEL_5D], momentum_universe=stored["universe"]
    )
    assert report.models == (MODEL_5D,) and f"models named: {MODEL_5D}" in report.summary()
    assert {
        r.horizon_record_id for r in store.trace_fills(db, RUN) if r.horizon_record_id
    }  # the main model's records only


def test_the_command_needs_a_model_and_reads_name_at_version():
    with pytest.raises(SystemExit):
        runner.main(
            ["--run-key", "x", "--from", "2026-12-01", "--to", "2026-12-04", "--momentum-universe", "A"]
        )
    with pytest.raises(SystemExit):  # and the universe is required too
        runner.main(["--run-key", "x", "--from", "2026-12-01", "--to", "2026-12-04", "--model", MODEL_5D])
    assert runner.parse_model("a_model") == source.ModelRef("a_model", None)
    assert runner.parse_model("a_model@v2.1") == source.ModelRef("a_model", "v2.1")
    with pytest.raises(runner.RunnerError):
        runner.parse_model("@v1")


# ------------------------------------------------------------------------------ Momentum's declared universe


def test_the_run_must_declare_momentums_universe_and_it_is_never_defaulted(stored):
    db = stored["db"]
    with pytest.raises(TypeError):  # no default: the argument is required
        runner.run_and_persist(db, run_key=RUN, sessions=SESSIONS, models=[MODEL_5D])
    before = _count(db)
    for bad in ([], None, [1, 1], [0], [-3], ["P0E0"], [True]):
        with pytest.raises(runner.RunnerError):
            runner.run_and_persist(
                db, run_key=RUN, sessions=SESSIONS, models=[MODEL_5D], momentum_universe=bad
            )
    assert _count(db) == before


def test_the_declared_universe_is_stored_on_the_run_and_limits_what_momentum_ranks(stored):
    db = stored["db"]
    first_three = stored["universe"][:3]
    runner.run_and_persist(
        db, run_key=RUN, sessions=SESSIONS, models=[MODEL_5D], momentum_universe=first_three
    )
    run = db.scalar(select(SimRun).where(SimRun.run_key == RUN))
    text, sha = store.universe_fingerprint(first_three)
    assert (
        run.momentum_universe == text == str(sorted(first_three)).replace(" ", "")
        and run.momentum_universe_sha256 == sha
    )
    assert len(sha) == 64
    # momentum buys and blocks only stocks inside the universe it declared
    for model in (SimFill, SimBlock):
        ids = set(db.scalars(select(model.security_id).where(model.policy == "momentum")))
        assert ids <= set(first_three)
    # the order of the ids does not change the run; the same call again adds nothing
    again = runner.run_and_persist(
        db, run_key=RUN, sessions=SESSIONS, models=[MODEL_5D], momentum_universe=list(reversed(first_three))
    )
    assert again.rows_created == 0
    # another universe under the same run key is a different run: refused, nothing written
    before = _count(db)
    with pytest.raises(store.ReplayMismatchError):
        runner.run_and_persist(
            db, run_key=RUN, sessions=SESSIONS, models=[MODEL_5D], momentum_universe=stored["universe"]
        )
    assert _count(db) == before


def test_a_universe_of_symbols_is_resolved_on_the_first_session_and_unknown_symbols_refuse(stored, tmp_path):
    db, ids = stored["db"], stored["ids"]
    first = date.fromisoformat(SESSIONS[0])
    assert runner.resolve_universe(db, "P0E0, P0E1", first) == tuple(sorted((ids["P0E0"], ids["P0E1"])))
    listing = tmp_path / "universe.txt"
    listing.write_text("# my momentum list\nP0E2\nP0E3 , P0E4  # one more\n\n", encoding="utf-8")
    assert runner.resolve_universe(db, str(listing), first) == tuple(
        sorted(ids[s] for s in ("P0E2", "P0E3", "P0E4"))
    )
    for bad in ("P0E0,NOSUCHSTOCK", "", "  ,  ", "P0E0,P0E0", "p0e1,P0E1"):
        with pytest.raises(runner.RunnerError):
            runner.resolve_universe(db, bad, first)
    with pytest.raises(runner.RunnerError, match="NOSUCHSTOCK"):
        runner.resolve_universe(db, "NOSUCHSTOCK", first)


# ------------------------------------------------------- #284 Task 7: brain-plan and 5D dry runs, one universe

BRAIN_FROM, BRAIN_TO = date(2026, 9, 23), date(2026, 9, 25)  # the golden-day market's last three sessions
BRAIN_MODEL = "f5g_brain_model"
ISOLATED = ("horizon_records", "positions", "orders", "signals", "ml_models")


def _brain_model(db, *, version="v1", train_end=datetime(2026, 6, 30, tzinfo=IST)):
    from swing_trade_ml.db.models import MLModel

    row = MLModel(
        name=BRAIN_MODEL,
        version=version,
        algorithm="stub",
        status="TRAINED",
        model_role="prod",
        train_end=train_end,
        prediction_horizon_days=5,
    )
    db.add(row)
    db.flush()
    return row


@pytest.fixture()
def brain_world(db_session, market):  # noqa: F811 - `market` is the golden-day fixture
    """The golden-day market (3 GOLD stocks, NIFTY, INDIA VIX) with an identity per GOLD stock, one named model
    trained well before the window, and its stored score of 0.9 for every stock on every session."""
    from swing_trade_ml.db.models import Prediction
    from swing_trade_ml.services.identity import PROVIDER_KITE_TOKEN, writer

    db = db_session
    sids: dict[str, int] = {}
    for symbol, instrument_id in sorted(market.items()):
        inst = db.get(Instrument, instrument_id)
        sid = writer.create_security(db, name=f"{symbol} Ltd")
        writer.set_symbol(db, sid, symbol, date(2000, 1, 1))
        writer.add_alias(db, sid, PROVIDER_KITE_TOKEN, str(inst.instrument_token))
        sids[symbol] = sid
    model = _brain_model(db)
    for day in runner.trading_sessions(BRAIN_FROM, BRAIN_TO):
        ts = datetime.fromisoformat(day).replace(tzinfo=IST)
        for instrument_id in market.values():
            db.add(
                Prediction(
                    model_id=model.id,
                    instrument_id=instrument_id,
                    ts=ts,
                    predicted_class=1,
                    probability=0.9,
                    price_at_prediction=100.0,
                    features={},
                )
            )
    db.flush()
    return {"db": db, "sids": sids, "model": source.ModelRef(BRAIN_MODEL, "v1"), "model_id": model.id}


def _brain_run(bw, **kw):
    args = {
        "run_key": "f5g-p1",
        "start": BRAIN_FROM,
        "end": BRAIN_TO,
        "model": bw["model"],
        "universe": sorted(bw["sids"].values()),
        "rule_version": "brain-plan",
        "setups": ("setup-19",),
        "release": False,
    }
    args.update(kw)
    return runner.run_brain_plan(bw["db"], **args)


def _isolated_counts(db) -> dict[str, tuple]:
    """Row count and a checksum of every row per customer table (the test's own formula, not the runner's)."""
    from sqlalchemy import text

    return {
        t: tuple(
            db.execute(
                text(
                    f"select count(*), md5(coalesce(string_agg(t::text, '|' order by t::text), '')) from {t} t"
                )
            ).one()
        )
        for t in ISOLATED
    }


def test_select_specs_runs_a_small_subset_with_the_validation_portfolio():
    from swing_trade_ml.simulation.cohorts import build_matrix
    from swing_trade_ml.simulation.identity import Policy

    specs = build_matrix()
    assert runner.select_specs(specs) == specs  # default: all 100
    two = runner.select_specs(specs, portfolios=2)
    assert len(two) == 7 and sum(not s.counts_in_comparison for s in two) == 1
    assert {s.setup_key for s in two if s.counts_in_comparison} == {"setup-01", "setup-02"}
    one = runner.select_specs(specs, setups=["setup-19"])
    assert len(one) == 4
    assert {s.policy for s in one if s.counts_in_comparison} == set(Policy)
    (validation,) = [s for s in one if not s.counts_in_comparison]
    assert validation.setup_key == "setup-19" and validation.policy is Policy.BRAIN_FILTERED
    for bad in ({"portfolios": 0}, {"portfolios": 34}, {"setups": ["setup-99"]}, {"setups": []}):
        with pytest.raises(runner.RunnerError):
            runner.select_specs(specs, **bad)


def test_brain_plan_dry_run_one_universe_honest_modes_and_nothing_stored(brain_world, monkeypatch, tmp_path):
    import json

    from swing_trade_ml.simulation.identity import Policy
    from swing_trade_ml.simulation.rules import OPTIONAL_INPUTS

    db = brain_world["db"]
    monkeypatch.setattr(store, "persist_run", lambda *a, **k: pytest.fail("a dry run must not persist"))
    sims, isolated = _count(db), _isolated_counts(db)
    path = tmp_path / "p1.json"
    report = _brain_run(brain_world, report_path=path)

    # nothing stored, customer tables unchanged
    assert _count(db) == sims and _isolated_counts(db) == isolated
    assert report.persisted is False
    assert report.isolation["unchanged"] is True and report.isolation["before"] == report.isolation["after"]
    assert set(report.isolation["before"]) == set(ISOLATED)
    assert all(set(v) == {"count", "checksum"} and v["checksum"] for v in report.isolation["before"].values())

    # the run's identity
    assert report.policy_version == "brain-plan:v1" and report.holding_period_sessions == 15
    assert report.model["id"] == brain_world["model_id"] and report.model["train_end"] == "2026-06-30"
    assert report.model["role"] == "prod" and report.prediction_horizon_days == 5
    assert report.window == {"first_session": "2026-09-23", "last_session": "2026-09-25", "sessions": 3}
    assert report.leakage_check["passed"] is True

    # 4 portfolios: setup-19 under each group, plus the validation portfolio on the Brain path
    assert report.portfolios["total"] == 4 and report.portfolios["compared"] == 3
    assert report.portfolios["validation"] == 1

    # one declared universe for all three groups
    universe = sorted(brain_world["sids"].values())
    assert report.universe == universe
    shas = {g["universe_sha256"] for g in report.groups.values()}
    assert len(shas) == 1 and set(report.groups) == {p.value for p in Policy}
    for ledger in report.ledgers.values():
        for rec in ledger.records:
            assert {f.security_id for f in rec.fills} | {b.security_id for b in rec.blocks} <= set(universe)

    # market modes: not applied to Momentum and Model-only, the mode history governs the Brain group
    assert report.groups["momentum"]["market_modes"] == "not applied (does not use the Brain banner)"
    assert report.groups["model_only"]["market_modes"] == "not applied (does not use the Brain banner)"
    assert (
        report.groups["brain_filtered"]["market_modes"]
        == "applied (recorded, else derived; unknown = no new trades)"
    )
    for ledger in report.ledgers.values():
        if ledger.spec.policy is Policy.BRAIN_FILTERED:
            assert OPTIONAL_INPUTS["market_modes"] not in ledger.not_applied
        else:
            assert OPTIONAL_INPUTS["market_modes"] in ledger.not_applied
            assert {r.market_mode for r in ledger.records} == {""}
    assert sum(report.mode_source_counts.values()) == 3
    assert sum(report.banner_disagreement.values()) == 2  # two decision days on the compared Brain portfolio

    # provenance: every stored score is counted, nothing is claimed original
    assert report.provenance_counts == {"unverified": 9}

    # comparison figures leave the validation portfolio out
    assert set(report.figures) == {p.value for p in Policy}
    assert all(f["portfolios"] == 1 for f in report.figures.values())
    assert report.validation["persona_key"] and report.validation["setup_key"] == "setup-19"
    assert report.validation["counts_in_comparison"] is False

    # blocks are split by cause
    for causes in report.blocks_by_cause.values():
        assert {"brain_word", "risk_gate", "account_rules"} <= set(causes)
    brain_blocks = report.blocks_by_cause["brain_filtered"]
    assert brain_blocks["risk_gate"] >= 1  # the Brain's DEFENSIVE gate holds the third stock back
    assert report.blocks_by_cause["model_only"]["brain_word"] == 0

    # limitations, integrity, reproducibility, timings
    text = " ".join(report.limitations)
    assert "Development database: diagnostics only." in report.limitations
    assert "Training-cutoff check: passed" in text and "Input availability: " in text
    assert any("ExitPolicy" in f for f in report.facts) and any("30 calendar days" in f for f in report.facts)
    assert "survivor bias" in text and "deployable" in text
    assert report.integrity["ok"] is True and report.integrity["portfolio_days"] == 12
    assert report.integrity["equity_mismatches"] == 0 and report.integrity["negative_cash"] == 0
    assert report.reproducibility["identical"] is True and report.reproducibility["differences"] == []
    assert bg.NO_BUDGET_LIMITATION in report.limitations
    assert {"momentum", "model_only", "brain_filtered"} <= set(report.timings["groups_s"])
    assert report.timings["brain_portfolio_days"] == 4  # 2 Brain portfolios x 2 decision days

    # JSON, written where asked
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data == json.loads(json.dumps(report.to_dict())) and "ledgers" not in data


def test_a_row_changed_in_place_is_flagged_by_the_checksum(brain_world, monkeypatch):
    """Criterion 10: a customer row updated in place during the run keeps the row count but changes the checksum, and
    the run reports the tables as changed."""
    from sqlalchemy import text

    from swing_trade_ml.simulation import predictions

    real = predictions.read_scores

    def touching(db, *a, **k):
        db.execute(
            text("update ml_models set algorithm = 'touched' where id = :i"), {"i": brain_world["model_id"]}
        )
        return real(db, *a, **k)

    monkeypatch.setattr(predictions, "read_scores", touching)
    iso = _brain_run(brain_world, check_reproducible=False).isolation
    assert iso["unchanged"] is False
    assert iso["before"]["ml_models"]["count"] == iso["after"]["ml_models"]["count"]
    assert iso["before"]["ml_models"]["checksum"] != iso["after"]["ml_models"]["checksum"]
    assert all(iso["before"][t] == iso["after"][t] for t in ISOLATED if t != "ml_models")


def test_a_stored_run_repeats_without_new_rows_and_the_page_shows_the_reports_figures(brain_world):
    """I1 end to end: run -> persist (with its RunMeta and Brain days) -> persist again (nothing new) -> the Paper
    Trading Observatory's run summary, worked out from the stored rows, equals the in-memory report's figures."""
    from swing_trade_ml.db.models import SimBrainDay
    from swing_trade_ml.services import paper_observatory

    db = brain_world["db"]
    sims, isolated = _count(db), _isolated_counts(db)
    report = _brain_run(brain_world, dry_run=False, check_reproducible=False)
    assert report.persisted is True and report.stored["created"]["sim_runs"] == 1
    assert report.isolation["unchanged"] is True and _isolated_counts(db) == isolated
    assert _count(db) != sims

    run = db.scalar(select(SimRun).where(SimRun.run_key == "f5g-p1"))
    assert run.id == report.stored["run_id"]
    assert (
        run.policy_version,
        run.holding_period_sessions,
        run.run_kind,
        run.model_id,
        run.model_name,
        run.model_version,
        run.prediction_horizon_days,
        run.model_train_end,
    ) == ("brain-plan:v1", 15, "historical", brain_world["model_id"], BRAIN_MODEL, "v1", 5, date(2026, 6, 30))
    assert run.limitations == [*report.limitations, *report.facts]
    assert any(line.startswith("Training-cutoff check: passed") for line in run.limitations)
    assert any(line.startswith("Input availability: ") for line in run.limitations)
    assert run.mode_source_counts == report.mode_source_counts
    assert run.provenance_counts == report.provenance_counts
    brain_days = db.scalar(select(func.count()).select_from(SimBrainDay))
    assert brain_days == sum(len(days) for days in report.brain_days.values()) > 0
    model_fills = [f for f in db.scalars(select(SimFill)) if f.policy != "momentum"]
    assert all(f.prediction_id and f.provenance and f.horizon_record_id is None for f in model_fills)

    stored = {**_count(db), "sim_brain_days": brain_days}
    again = _brain_run(brain_world, dry_run=False, check_reproducible=False)
    assert sum(again.stored["created"].values()) == 0 and again.stored["run_id"] == run.id
    assert {
        **_count(db),
        "sim_brain_days": db.scalar(select(func.count()).select_from(SimBrainDay)),
    } == stored

    summary = paper_observatory.run_summary(db, run.id)
    groups = {g["policy"]: g for g in summary["groups"]}
    assert set(report.figures) <= set(groups)
    for policy, fig in report.figures.items():
        g = groups[policy]
        members = [r for r in summary["portfolios"] if r["policy"] == policy and r["counts_in_comparison"]]
        assert g["portfolios"] == fig["portfolios"], policy
        assert g["zero_trade_portfolios"] == fig["zero_trade_portfolios"], policy
        assert g["mean_return"] == pytest.approx(fig["mean_return"]), policy
        assert g["blocked"]["total"] == fig["blocked"], policy
        assert sum(r["fills"] for r in members) == fig["fills"], policy
        # max drawdown: the report's figures (from the ledgers) match the page's (from the stored rows)
        assert g["worst_drawdown"] == pytest.approx(fig["max_drawdown_worst"]), policy
        assert {r["persona_key"]: r["max_drawdown"] for r in members} == pytest.approx(
            fig["max_drawdown_by_portfolio"]
        ), policy
    assert [v["persona_key"] for v in summary["validation_excluded"]] == [report.validation["persona_key"]]
    assert summary["limitations"] == {"source": "run", "items": run.limitations}
    assert summary["market_mode_coverage"] == {"source": "run", "counts": report.mode_source_counts}
    assert summary["provenance_mix"] == {"source": "run", "counts": report.provenance_counts}


def test_p1_and_p3_are_separate_reports_and_mixing_them_is_refused(brain_world):
    from swing_trade_ml.simulation.ledger import compare_by_policy
    from swing_trade_ml.simulation.rules import MixedRuleVersions

    p1 = _brain_run(brain_world, check_reproducible=False)
    p3 = _brain_run(brain_world, run_key="f5g-p3", rule_version="hz-rules-v1/5D", check_reproducible=False)
    assert (p1.policy_version, p3.policy_version) == ("brain-plan:v1", "hz-rules-v1:5D")
    assert p3.holding_period_sessions == 5 and p1.run_key != p3.run_key
    mixed = {**{f"p1:{k}": v for k, v in p1.ledgers.items()}, **{f"p3:{k}": v for k, v in p3.ledgers.items()}}
    with pytest.raises(MixedRuleVersions):
        compare_by_policy(mixed)
    with pytest.raises(MixedRuleVersions):
        runner.combine_figures([p1, p3])
    assert runner.combine_figures([p1]) == p1.figures
    # Run R stores next to Run P: its prediction-cited rows are traced by what they cite, not by the rule version
    stored = _brain_run(
        brain_world, run_key="f5g-p3", rule_version="hz-rules-v1/5D", check_reproducible=False, dry_run=False
    )
    assert stored.persisted and stored.stored["created"]["sim_runs"] == 1
    assert stored.figures == p3.figures
    with pytest.raises(runner.RunnerError, match="research-only"):
        _brain_run(brain_world, rule_version="hz-rules-v1/15D")


def test_a_window_touching_train_end_is_refused_before_any_work(brain_world, monkeypatch):
    from swing_trade_ml.simulation import modes, predictions

    db = brain_world["db"]
    monkeypatch.setattr(predictions, "read_scores", lambda *a, **k: pytest.fail("no work before the check"))
    monkeypatch.setattr(modes, "modes_for_sessions", lambda *a, **k: pytest.fail("no work before the check"))
    _brain_model(db, version="leaky", train_end=datetime(2026, 9, 23, tzinfo=IST))
    with pytest.raises(predictions.TrainingLeakError):
        _brain_run(brain_world, model=source.ModelRef(BRAIN_MODEL, "leaky"))
    _brain_model(db, version="unknown-end", train_end=None)
    with pytest.raises(predictions.TrainingLeakError):
        _brain_run(brain_world, model=source.ModelRef(BRAIN_MODEL, "unknown-end"))


def test_the_command_runs_a_policy_and_writes_the_report(monkeypatch, tmp_path):
    seen = {}

    def fake_resolve(db, spec, on):
        seen["universe"] = (spec, on)
        return (11, 12)

    checks = {"isolation": {"unchanged": True}, "integrity": {"ok": True}}

    def fake_run(db, **kw):
        seen.update(kw)
        return runner.DryRunReport(run_key=kw["run_key"], policy_version="brain-plan:v1", **checks)

    monkeypatch.setattr(runner, "resolve_universe", fake_resolve)
    monkeypatch.setattr(runner, "run_brain_plan", fake_run)
    path = tmp_path / "report.json"
    argv = ["--run-key", "p1", "--from", "2026-12-01", "--to", "2026-12-04", "--model", "m@v1"]
    code = runner.main(
        [
            *argv,
            "--policy",
            "brain-plan",
            "--universe",
            "A,B",
            "--portfolios",
            "1",
            "--setup",
            "setup-19",
            "--report",
            str(path),
        ]
    )
    assert code == 0
    assert seen["rule_version"] == "brain-plan" and seen["universe"] == (11, 12)
    assert seen["portfolios"] == 1 and seen["setups"] == ["setup-19"] and seen["report_path"] == str(path)
    assert seen["model"] == source.ModelRef("m", "v1")
    assert seen["dry_run"] is True  # nothing is stored unless --store is given
    assert seen["check_reproducible"] is True
    assert (
        runner.main([*argv, "--policy", "brain-plan", "--universe", "A,B", "--store", "--no-repeat-check"])
        == 0
    )
    assert seen["dry_run"] is False and seen["check_reproducible"] is False
    # --store keeps nothing when the run touched a customer table or its ledgers do not add up
    for broken in ({"isolation": {"unchanged": False}}, {"integrity": {"ok": False}}):
        checks.update(broken)
        assert runner.main([*argv, "--policy", "brain-plan", "--universe", "A,B", "--store"]) == 2
        checks.update({"isolation": {"unchanged": True}, "integrity": {"ok": True}})
    with pytest.raises(SystemExit):  # --store belongs to a policy run
        runner.main([*argv, "--momentum-universe", "A", "--store"])
    with pytest.raises(SystemExit):  # a policy run needs its one universe
        runner.main([*argv, "--policy", "brain-plan"])
    with pytest.raises(SystemExit):  # only the two Feature 5 policies
        runner.main([*argv, "--policy", "hz-rules-v1/15D", "--universe", "A"])
    url = "postgresql+psycopg://u@localhost/swing_trade_ml"
    assert runner.main([*argv, "--policy", "brain-plan", "--universe", "A"], database_url=url) == 2


# --- reproducibility (criterion 12) and max drawdown --------------------------------------------------


def test_a_run_with_slow_modules_repeats_identically_with_no_fallback(brain_world, monkeypatch):
    """M12 (shared) and M03 (account) overrun their (tiny) time budget on every day. In a simulation run they still
    answer, so nothing falls back for being slow and the repeat run is identical; the limitation is listed."""
    _make_slow(monkeypatch, sleep_s=0.02)
    report = _brain_run(brain_world)
    assert "M12" not in report.dropped_modules and "M03" not in report.dropped_modules, report.dropped_modules
    for days in report.brain_days.values():
        for day in days:
            assert not any("too slow" in why for why in day.dropped.values()), day.dropped
    assert report.reproducibility == {
        "checked": True,
        "identical": True,
        "differences": [],
        "repeat_s": report.reproducibility["repeat_s"],
    }
    assert bg.NO_BUDGET_LIMITATION in report.limitations
    assert not any("too slow" in line for line in report.limitations)


def _ledger(key, equities, balance=100.0, counts=True, policy=None):
    from swing_trade_ml.simulation.cohorts import PortfolioSpec
    from swing_trade_ml.simulation.identity import Policy
    from swing_trade_ml.simulation.ledger import PortfolioLedger, SessionRecord

    spec = PortfolioSpec(
        persona_key=key,
        policy=policy or Policy.MOMENTUM,
        setup_key="setup-01",
        balance_inr=balance,
        start_offset=0,
        counts_in_comparison=counts,
    )
    records = tuple(
        SessionRecord(f"2026-09-{i + 1:02d}", (), (), (), e, (), e, False) for i, e in enumerate(equities)
    )
    return PortfolioLedger(spec, records)


def test_max_drawdown_is_the_worst_peak_to_trough_fall_of_daily_equity():
    from swing_trade_ml.services.paper_observatory import max_drawdown

    up_down = _ledger("a", [110, 99, 120, 108, 125])  # 110 -> 99 is 10%, 120 -> 108 is 10%
    below_start = _ledger("b", [80, 90, 70])  # the starting balance is the first peak: 100 -> 70 is 30%
    flat = _ledger("c", [100, 100])
    assert runner.ledger_max_drawdown(up_down) == pytest.approx(0.10)
    assert runner.ledger_max_drawdown(below_start) == pytest.approx(0.30)
    assert runner.ledger_max_drawdown(flat) == 0.0
    for ledger in (up_down, below_start, flat):  # the same rule as the observatory page
        assert runner.ledger_max_drawdown(ledger) == pytest.approx(
            max_drawdown(ledger.spec.balance_inr, [r.equity for r in ledger.records])
        )
    figs = runner._drawdown_figures([below_start, up_down, flat])
    assert figs["max_drawdown_worst"] == pytest.approx(0.30)
    assert figs["max_drawdown_median"] == pytest.approx(0.10)
    assert list(figs["max_drawdown_by_portfolio"]) == ["a", "b", "c"]
    assert runner._drawdown_figures([]) == {
        "max_drawdown_worst": None,
        "max_drawdown_median": None,
        "max_drawdown_by_portfolio": {},
    }


def test_the_reports_drawdown_figures_leave_the_validation_portfolio_out(brain_world):
    report = _brain_run(brain_world, check_reproducible=False)
    validation_key = report.validation["persona_key"]
    for policy, fig in report.figures.items():
        compared = {
            k: v
            for k, v in report.ledgers.items()
            if v.spec.counts_in_comparison and v.spec.policy.value == policy
        }
        assert set(fig["max_drawdown_by_portfolio"]) == set(compared) and validation_key not in compared
        assert fig["max_drawdown_worst"] == max(runner.ledger_max_drawdown(v) for v in compared.values())
        assert fig["max_drawdown_median"] is not None
    assert report.validation["max_drawdown"] == runner.ledger_max_drawdown(report.ledgers[validation_key])


def test_report_differences_names_the_fields_that_differ():
    a = runner.DryRunReport(
        run_key="k",
        policy_version="brain-plan:v1",
        figures={"momentum": {"mean_return": 0.01, "fills": 3}},
        dropped_modules={},
        limitations=["x"],
        timings={"total_s": 1.0},
    )
    b = runner.DryRunReport(
        run_key="k",
        policy_version="brain-plan:v1",
        figures={"momentum": {"mean_return": 0.02, "fills": 3}},
        dropped_modules={"M12": {"portfolio_days": 1, "reasons": ["too slow"]}},
        limitations=["x", "y"],
        timings={"total_s": 9.0},  # timings are never compared
    )
    assert runner.report_differences(a, a) == []
    assert runner.report_differences(a, b) == [
        "dropped_modules.M12 (only in the repeat run)",
        "figures.momentum.mean_return",
        "limitations (length 1 vs 2)",
    ]


def test_a_forced_mismatch_reports_the_differing_field(brain_world, monkeypatch):
    """When the repeat differs, the reproducibility check names where (here: one group's mean return)."""
    from dataclasses import replace

    real, calls = runner._dry_run, []

    def drifting(db, **kw):
        report = real(db, **kw)
        calls.append(1)
        if len(calls) == 2:
            figures = {k: dict(v) for k, v in report.figures.items()}
            figures["momentum"]["mean_return"] += 0.001
            report = replace(report, figures=figures)
        return report

    monkeypatch.setattr(runner, "_dry_run", drifting)
    rep = _brain_run(brain_world).reproducibility
    assert rep["identical"] is False
    assert rep["differences"] == ["figures.momentum.mean_return"]
