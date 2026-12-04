"""#616 rows 6 and 8: every new score_ledger row says how its score was made, and the owner can read that.

Row 6 only RECORDS the recipe. It never changes how a score is computed. Old rows stay NULL ("recipe not
recorded", decision D6): nothing is inferred or backfilled.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.identity import ScoreLedger
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.ml import MLModel
from swing_trade_ml.db.models.trading import StockScore
from swing_trade_ml.ml import scoring
from swing_trade_ml.ml.scoring import InputRecipe
from swing_trade_ml.services import score_history
from swing_trade_ml.services.identity import ledger, resolve, writer
from swing_trade_ml.services.recipe_text import NOT_RECORDED, recipe_text

HEADERS = {"X-API-Key": "test-api-key"}
FRIDAY = date(2026, 11, 20)
_tokens = iter(range(616_100, 616_900))


def _instrument(db, symbol: str) -> Instrument:
    row = Instrument(
        instrument_token=next(_tokens),
        tradingsymbol=symbol,
        exchange="NSE",
        name=f"{symbol} Ltd",
        instrument_type="EQ",
        segment="NSE",
        is_active=True,
    )
    db.add(row)
    db.flush()
    return row


def _rows(db, symbol: str) -> list[ScoreLedger]:
    sid = resolve(db, symbol=symbol)
    return list(
        db.scalars(select(ScoreLedger).where(ScoreLedger.security_id == sid).order_by(ScoreLedger.id))
    )


def _expected_path_a(model: MLModel | None, name: str, version: str) -> InputRecipe:
    return InputRecipe(
        scorer="ml_swing.evaluate",
        caller="A",
        obv_basis=scoring.OBV_SERVED,
        bar_window="310/unrecorded",
        min_bars_gate=260,
        model={
            "id": None if model is None else model.id,
            "name": name,
            "version": version,
            "horizon_days": None if model is None else model.prediction_horizon_days,
            "artifact_sha16": None,
        },
        feature_code_sha=scoring.feature_code_sha(),
    )


def _a_recipe(**kw) -> dict:
    base = dict(  # noqa: C408
        scorer="x",
        caller="A",
        obv_basis=scoring.OBV_SERVED,
        bar_window="310/unrecorded",
        min_bars_gate=260,
        model={"id": 1, "name": "m", "version": "v1", "horizon_days": 5, "artifact_sha16": None},
        feature_code_sha=scoring.feature_code_sha(),
    )
    base.update(kw)
    return InputRecipe(**base).to_dict()


# --- the ledger itself ----------------------------------------------------------------------------------


def test_append_score_stores_the_recipe_and_its_id(db_session):
    sid = writer.ensure_for_instrument(db_session, _instrument(db_session, "R6STORE"))
    recipe = _a_recipe()
    ledger.append_score(
        db_session, security_id=sid, session_date=FRIDAY, source="v1_scan", score=0.61, recipe=recipe
    )
    (row,) = _rows(db_session, "R6STORE")
    assert row.recipe_id == recipe["recipe_id"] and row.recipe == recipe


def test_same_value_and_same_recipe_is_a_no_op_but_a_different_recipe_is_a_revision(db_session):
    sid = writer.ensure_for_instrument(db_session, _instrument(db_session, "R6REV"))
    a, b = _a_recipe(), _a_recipe(min_bars_gate=220)
    kw = {"security_id": sid, "session_date": FRIDAY, "source": "v1_scan", "score": 0.61}
    assert ledger.append_score(db_session, recipe=a, **kw).created
    assert not ledger.append_score(db_session, recipe=a, **kw).created
    assert not ledger.append_score(db_session, **kw).created, "no recipe given: nothing new to say"
    second = ledger.append_score(db_session, recipe=b, **kw)
    assert second.created and second.revision == 2
    rows = _rows(db_session, "R6REV")
    assert [r.recipe_id for r in rows] == [a["recipe_id"], b["recipe_id"]]
    assert rows[1].supersedes_id == rows[0].id


def test_a_row_written_without_a_recipe_stays_null(db_session):
    sid = writer.ensure_for_instrument(db_session, _instrument(db_session, "R6NULL"))
    ledger.append_score(db_session, security_id=sid, session_date=FRIDAY, source="v1_scan", score=0.5)
    (row,) = _rows(db_session, "R6NULL")
    assert (row.recipe_id, row.recipe) == (None, None)


# --- Path A: the scan and the tracker -------------------------------------------------------------------


def test_a_scan_score_is_stamped_with_the_path_a_recipe(db_session):
    model = MLModel(name="r6model", version="v3", algorithm="x", prediction_horizon_days=5)
    db_session.add(model)
    db_session.flush()
    inst = _instrument(db_session, "R6SCAN")
    score_history.record_stock_scores(db_session, [(inst.id, 0.6123456789, "r6model:v3")], 0.4, today=FRIDAY)
    (row,) = _rows(db_session, "R6SCAN")
    expected = _expected_path_a(model, "r6model", "v3")
    assert row.recipe_id == expected.recipe_id
    assert (
        row.recipe["caller"] == "A"
        and row.recipe["min_bars_gate"] == 260
        and row.recipe["bar_window"].startswith("310/")
    )
    assert row.recipe["feature_code_sha"] == scoring.feature_code_sha()
    assert row.recipe["model"]["id"] == model.id
    assert row.recipe["model"]["horizon_days"] == 5


def test_stamping_changes_no_score(db_session):
    """The number in the ledger and in the display trail is exactly what the scan handed in."""
    inst = _instrument(db_session, "R6SAME")
    score = 0.123456789012345
    score_history.record_stock_scores(db_session, [(inst.id, score, "r6x:v1")], 0.4, today=FRIDAY)
    (row,) = _rows(db_session, "R6SAME")
    assert row.score == score
    shown = db_session.scalar(select(StockScore).where(StockScore.instrument_id == inst.id))
    assert shown.score == score


def test_the_tracker_scan_is_stamped_too_and_a_gap_row_carries_no_recipe(db_session):
    a, b = _instrument(db_session, "R6TRKA"), _instrument(db_session, "R6TRKB")
    score_history.record_stock_scores(
        db_session,
        [(a.id, 0.7, "r6x:v1")],
        0.4,
        today=FRIDAY,
        universe=[a.id, b.id],
        source="tracker",
        reasons={b.id: "no candles"},
    )
    (ra,) = _rows(db_session, "R6TRKA")
    (rb,) = _rows(db_session, "R6TRKB")
    assert ra.recipe_id is not None and ra.recipe["caller"] == "A"
    assert (rb.status, rb.recipe_id, rb.recipe) == ("missing", None, None)


def test_a_rescore_with_the_same_number_and_recipe_writes_nothing_new(db_session):
    inst = _instrument(db_session, "R6AGAIN")
    for _ in range(2):
        score_history.record_stock_scores(db_session, [(inst.id, 0.6, "r6x:v1")], 0.4, today=FRIDAY)
    assert len(_rows(db_session, "R6AGAIN")) == 1


# --- Path C: the brain run import -----------------------------------------------------------------------


def _brain_run(
    db, run_id: str, symbol: str, *, started: datetime | None = None, context: dict | None = None
) -> None:
    run = BrainRun(
        id=run_id,
        kind="nightly",
        as_of=datetime(2026, 11, 20, 15, 50, tzinfo=IST),
        book="paper",
        live=True,
        status="done",
        context=context,
    )
    if started is not None:
        run.started_at = started
    db.add(run)
    db.flush()
    db.add(
        BrainDecision(
            run_id=run_id,
            symbol=symbol,
            kind="idea",
            word="WATCH",
            confidence=0.71,
            score_source="model",
            horizon_days=15,
        )
    )
    db.flush()


def test_a_fresh_brain_run_is_stamped_with_the_path_c_recipe(db_session):
    _instrument(db_session, "R6BRAIN")
    _brain_run(db_session, "r6-run", "R6BRAIN")
    assert ledger.append_from_brain_run(db_session, "r6-run") == 1
    (row,) = _rows(db_session, "R6BRAIN")
    expected = InputRecipe(
        scorer="predict.predict_instrument",
        caller="C",
        obv_basis=scoring.OBV_SERVED,
        bar_window="400/unrecorded",
        min_bars_gate=scoring.LEGACY_PATH_B_GATE,
        model={"id": None, "name": None, "version": None, "horizon_days": None, "artifact_sha16": None},
        feature_code_sha=scoring.feature_code_sha(),
    )
    assert row.recipe_id == expected.recipe_id
    assert row.score == 0.71
    assert row.model_name == "" and row.model_version == "", "the brain still stores no model identity"


def test_an_old_brain_run_imported_late_is_not_stamped(db_session):
    """Stamping today's code onto a run made weeks ago would be a guess (D6)."""
    _instrument(db_session, "R6OLDRUN")
    _brain_run(db_session, "r6-old", "R6OLDRUN", started=datetime.now(UTC) - timedelta(days=10))
    assert ledger.append_from_brain_run(db_session, "r6-old") == 1
    (row,) = _rows(db_session, "R6OLDRUN")
    assert (row.recipe_id, row.recipe) == (None, None)


def test_backfilled_old_history_stays_not_recorded(db_session):
    inst = _instrument(db_session, "R6BACK")
    db_session.add(
        StockScore(
            instrument_id=inst.id,
            as_of=FRIDAY,
            score=0.5,
            band="easing",
            model_version="r6x:v1",
            model_name="r6x",
        )
    )
    db_session.flush()
    ledger.backfill_from_stock_scores(db_session)
    (row,) = _rows(db_session, "R6BACK")
    assert row.source == "backfill" and (row.recipe_id, row.recipe) == (None, None)


# --- row 8: plain-English text and the owner endpoint ---------------------------------------------------


def test_recipe_text_in_plain_english():
    rec = _a_recipe(
        model={
            "id": 4,
            "name": "swing_classifier",
            "version": "v3",
            "horizon_days": 5,
            "artifact_sha16": None,
        }
    )
    assert recipe_text(rec) == "Scored by the classic bot, 310 days of prices, model swing_classifier v3"
    brain = _a_recipe(
        caller="C",
        bar_window="400/unrecorded",
        model={"id": None, "name": None, "version": None, "horizon_days": None, "artifact_sha16": None},
    )
    assert recipe_text(brain) == "Scored by the TradeMind brain, 400 days of prices, model not recorded"


def test_old_rows_read_recipe_not_recorded():
    assert recipe_text(None) == NOT_RECORDED == "recipe not recorded"


def test_the_owner_endpoint_shows_each_score_with_its_recipe_text(client, db_session):
    inst = _instrument(db_session, "R6API")
    sid = writer.ensure_for_instrument(db_session, inst)
    rec = _a_recipe(
        model={
            "id": 4,
            "name": "swing_classifier",
            "version": "v3",
            "horizon_days": 5,
            "artifact_sha16": None,
        }
    )
    ledger.append_score(
        db_session,
        security_id=sid,
        session_date=FRIDAY,
        source="v1_scan",
        score=0.6,
        horizon_days=5,
        model_name="swing_classifier",
        model_version="v3",
        recipe=rec,
    )
    ledger.append_score(
        db_session, security_id=sid, session_date=FRIDAY - timedelta(days=1), source="backfill", score=0.5
    )
    db_session.commit()
    r = client.get("/api/v1/ml/score-recipes/R6API", headers=HEADERS)
    assert r.status_code == 200, r.text
    body = r.json()
    assert [g["horizon_days"] for g in body["groups"]] == [5, None]
    rows = {x["date"]: x for g in body["groups"] for x in g["rows"]}
    assert (
        rows["2026-11-20"]["recipe_text"]
        == "Scored by the classic bot, 310 days of prices, model swing_classifier v3"
    )
    assert rows["2026-11-20"]["recipe_id"] == rec["recipe_id"]
    assert (
        rows["2026-11-19"]["recipe_text"] == "recipe not recorded" and rows["2026-11-19"]["recipe_id"] is None
    )


def test_the_recipe_endpoint_is_not_open_to_anonymous_callers(client):
    assert client.get("/api/v1/ml/score-recipes/ANY").status_code in (401, 403)


# --- F-R2: the brain recipe reads the model the run recorded --------------------------------------------


def test_a_brain_run_with_a_recorded_model_stamps_that_model_and_a_swap_changes_the_recipe_id(db_session):
    _instrument(db_session, "R6BRMOD")
    _instrument(db_session, "R6BRMOD2")
    ctx = lambda v: {  # noqa: E731
        "data_manifest": {
            "score_model": {
                "model_id": 9,
                "name": "swing_classifier",
                "version": v,
                "artifact_sha256": "ab" * 32,
                "horizon_days": 15,
            }
        }
    }
    _brain_run(db_session, "r6-m1", "R6BRMOD", context=ctx("v3"))
    _brain_run(db_session, "r6-m2", "R6BRMOD2", context=ctx("v4"))
    ledger.append_from_brain_run(db_session, "r6-m1")
    ledger.append_from_brain_run(db_session, "r6-m2")
    (r1,) = _rows(db_session, "R6BRMOD")
    (r2,) = _rows(db_session, "R6BRMOD2")
    assert r1.recipe["model"] == {
        "id": 9,
        "name": "swing_classifier",
        "version": "v3",
        "horizon_days": 15,
        "artifact_sha16": "ab" * 8,
    }
    assert r1.recipe_id != r2.recipe_id, "a model swap must be visible in the recipe id"
    assert recipe_text(r1.recipe).endswith("model swing_classifier v3")


def test_a_brain_run_with_no_recorded_model_keeps_the_model_null_and_does_not_guess_the_active_one(
    db_session,
):
    db_session.add(
        MLModel(name="activeguess", version="v9", algorithm="x", prediction_horizon_days=15, status="active")
    )
    db_session.flush()
    _instrument(db_session, "R6BRNONE")
    _brain_run(db_session, "r6-none", "R6BRNONE")
    ledger.append_from_brain_run(db_session, "r6-none")
    (row,) = _rows(db_session, "R6BRNONE")
    assert row.recipe["model"] == {
        "id": None,
        "name": None,
        "version": None,
        "horizon_days": None,
        "artifact_sha16": None,
    }
    assert recipe_text(row.recipe).endswith("model not recorded")


# --- F-D1: no cross-horizon mixing ----------------------------------------------------------------------


def test_five_ten_and_fifteen_day_rows_on_one_date_stay_in_three_separate_groups(client, db_session):
    inst = _instrument(db_session, "R6HORIZ")
    sid = writer.ensure_for_instrument(db_session, inst)
    for h, score in ((5, 0.51), (10, 0.52), (15, 0.53)):
        ledger.append_score(
            db_session,
            security_id=sid,
            session_date=FRIDAY,
            source="v1_scan",
            score=score,
            horizon_days=h,
            model_name=f"m{h}",
            model_version="v1",
            recipe=_a_recipe(
                model={"id": h, "name": f"m{h}", "version": "v1", "horizon_days": h, "artifact_sha16": None}
            ),
        )
    db_session.commit()
    r = client.get("/api/v1/ml/score-recipes/R6HORIZ", headers=HEADERS)
    assert r.status_code == 200, r.text
    groups = r.json()["groups"]
    assert [g["horizon_days"] for g in groups] == [5, 10, 15]
    assert [g["label"] for g in groups] == ["5-day scores", "10-day scores", "15-day scores"]
    for g in groups:
        assert len(g["rows"]) == 1
        (row,) = g["rows"]
        assert row["horizon_days"] == g["horizon_days"]
        assert row["score"] == {5: 0.51, 10: 0.52, 15: 0.53}[g["horizon_days"]]
    only15 = client.get("/api/v1/ml/score-recipes/R6HORIZ?horizon_days=15", headers=HEADERS).json()["groups"]
    assert [g["horizon_days"] for g in only15] == [15]


def test_recipe_endpoint_resolves_todays_symbol_and_refuses_the_old_one(client, db_session):
    """Identity review hook (KEYED_MODULES in test_identity_cross_module).

    It keys by security id and resolves the symbol as of today: today's symbol shows the stock's rows,
    and the pre-rename symbol is not found."""
    from identity_fixtures import seed_renamed_stock

    renamed = seed_renamed_stock(db_session)
    ledger.append_score(
        db_session,
        security_id=renamed.security_id,
        session_date=FRIDAY,
        source="v1_scan",
        score=0.61,
        horizon_days=5,
        model_name="swing_classifier",
        model_version="v3",
    )
    db_session.commit()
    now = client.get(f"/api/v1/ml/score-recipes/{renamed.new_symbol}", headers=HEADERS)
    assert now.status_code == 200
    rows = [row for g in now.json()["groups"] for row in g["rows"]]
    assert [row["score"] for row in rows] == [0.61]
    assert client.get(f"/api/v1/ml/score-recipes/{renamed.old_symbol}", headers=HEADERS).status_code == 404
