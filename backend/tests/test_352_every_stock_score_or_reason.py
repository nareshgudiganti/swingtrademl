"""#352: every stock the brain decided on has a score or exactly one recorded skip reason with a known code.

Test only, fictional data. Live and replay runs. Reuses the brain run/decision builders and the #618 reason
codes; nothing in the source is changed."""

from __future__ import annotations

from datetime import date

import pytest

from brain_m18_fixtures import decision as make_decision
from brain_m18_fixtures import run as make_run
from swing_trade_ml.services import no_score_reason as nsr
from test_no_score_reason import _stock

# (symbol, bars of history, stored reason text, has a score)
STOCKS = [
    ("E352SCORED", 300, None, True),
    ("E352SHORT", 100, "No model score is available for this stock today.", False),
    ("E352STALE", 300, None, False),
    ("E352NOBARS", 0, None, False),
    ("E352TEXT", 300, "No price data for this stock yet.", False),
    ("E352BADNUM", 300, "The model score for this stock is not a usable number today.", False),
]


@pytest.mark.parametrize("live", [True, False], ids=["live", "replay"])
def test_every_decided_stock_has_a_score_or_one_known_reason(db_session, monkeypatch, live):
    monkeypatch.setattr(nsr, "_model_is_active", lambda db: True)
    run = make_run(db_session, f"e352-{live}", live=live)
    for symbol, bars, text, scored in STOCKS:
        if bars:
            _stock(
                db_session,
                symbol,
                bars,
                newest=date(2026, 10, 9) if symbol == "E352STALE" else run.as_of.date(),
            )
        make_decision(
            db_session,
            run.id,
            symbol,
            "WATCH",
            confidence=0.6 if scored else None,
            reasons=(text,) if text else ("Nothing notable.",),
        )
    from swing_trade_ml.brain import service

    decided = service.decisions_for(db_session, run.id)
    unscored = [(d.symbol, d.reasons) for d in decided if d.confidence is None]
    out = nsr.for_decisions(db_session, unscored, run)

    assert {s for s, _ in unscored} == {s for s, _, _, scored in STOCKS if not scored}
    # exactly one reason per unscored stock, none for a scored one, every code known, every text plain
    assert set(out) == {s for s, _ in unscored} and len(out) == len(unscored)
    for symbol, got in out.items():
        assert got["code"] in nsr.REASON_TEXT, symbol
        assert got["text"].strip(), symbol
    assert "E352SCORED" not in out
    if not live:  # a replay never infers from bars: only its own recorded cause or `unknown`
        assert all(
            v["code"] in (nsr.NOT_REPLAYED, nsr.MISSING_BAR, nsr.MISSING_INPUT, nsr.UNKNOWN)
            for v in out.values()
        )
