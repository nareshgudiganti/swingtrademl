"""#715 / C2: is a ledger backfill needed before a screen stops falling back to the old score table?

`admin score-coverage` only COUNTS: how many old `stock_scores` rows the score ledger already covers, how many
it would still have to copy, and how many belong to an instrument with no permanent id yet. It writes nothing.
Fictional data."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from identity_fixtures import instrument
from swing_trade_ml.db.models.identity import ScoreLedger
from swing_trade_ml.db.models.trading import StockScore
from swing_trade_ml.services.identity import coverage, ledger, writer
from test_identity_admin import cli  # noqa: F401  (the fixture that runs the command on the test transaction)

D1, D2, D3 = date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3)


def _old(db, inst, day):
    db.add(
        StockScore(
            instrument_id=inst.id, as_of=day, score=0.5, band="easing", model_name="m", model_version="m:v1"
        )
    )
    db.flush()


def _linked(db, symbol):
    inst = instrument(db, symbol)
    inst.security_id = writer.ensure_for_instrument(db, inst)
    db.flush()
    return inst


def _seed(db):
    a = _linked(db, "COVA")
    _old(db, a, D1)
    _old(db, a, D2)
    ledger.append_score(
        db,
        security_id=a.security_id,
        session_date=D1,
        source="v1_scan",
        score=0.5,
        model_name="m",
        model_version="v1",
    )
    b = instrument(db, "COVB")  # no permanent id yet
    _old(db, b, D3)
    return a, b


def test_it_counts_covered_not_covered_and_unlinked_rows(db_session):
    _seed(db_session)
    out = coverage.stock_scores_in_ledger(db_session)
    assert (out["old_rows"], out["covered"], out["not_covered"], out["unlinked"]) == (3, 1, 1, 1)
    assert out["first_old_day"] == D1.isoformat() and out["first_ledger_day"] == D1.isoformat()
    assert out["backfill_needed"] == "yes"


def test_a_since_date_limits_the_count(db_session):
    _seed(db_session)
    out = coverage.stock_scores_in_ledger(db_session, since=D2)
    assert (out["old_rows"], out["covered"], out["not_covered"], out["unlinked"]) == (2, 0, 1, 1)


def test_the_command_is_read_only_and_after_a_backfill_none_is_needed(cli, db_session, capsys):  # noqa: F811
    _seed(db_session)
    before = len(list(db_session.scalars(select(ScoreLedger))))
    assert cli("score-coverage") == 0
    out = capsys.readouterr().out
    assert (
        "score-coverage: old_rows=3, covered=1, not_covered=1, unlinked=1" in out
        and "backfill_needed=yes" in out
    )
    assert len(list(db_session.scalars(select(ScoreLedger)))) == before  # nothing written
    assert cli("backfill-instruments") == 0
    assert cli("backfill-scores") == 0
    capsys.readouterr()
    assert cli("score-coverage") == 0
    after = capsys.readouterr().out
    assert "not_covered=0, unlinked=0" in after
    assert "backfill_needed=no" in after
