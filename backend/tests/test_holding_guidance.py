"""Table tests for the pure holding-guidance core (issue #381, slice S1).

No database, no clock: every case passes `now`. Week used: Mon 7 Dec 2026 (session 1), Tue 8 Dec (session 2).
Scores are 0-1, as stored.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime

import pytest

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.services import holding_guidance as hg
from swing_trade_ml.services.exit_policy import ExitPolicy

ENTRY_AT = datetime(2026, 12, 7, 10, 0, tzinfo=IST)
TUE_AFTER_CLOSE = datetime(2026, 12, 8, 16, 0, tzinfo=IST)
MODEL = "swing_classifier:v7"

POLICY = ExitPolicy(scale_out_at_pct=0.05, scale_out_fraction=0.5, time_stop_days=30)


def position(**kw) -> hg.PositionFacts:
    base = dict(  # noqa: C408
        entry_at=ENTRY_AT,
        entry_price=100.0,
        quantity=40,
        stop_loss=96.0,
        take_profit=108.0,
        scaled_out=False,
        entry_score=0.90,
        entry_model=MODEL,
    )
    base.update(kw)
    return hg.PositionFacts(**base)


def ctx(**kw) -> hg.GuidanceContext:
    base = dict(policy=POLICY, exit_confidence=0.35, min_confidence=0.55, auto=True, score_floor_exits=True)  # noqa: C408
    base.update(kw)
    return hg.GuidanceContext(**base)


def price(p: float | None = 99.0, at: datetime | None = None) -> hg.PriceFact:
    return hg.PriceFact(price=p, as_of=at if at is not None else datetime(2026, 12, 8, 15, 29, tzinfo=IST))


def trail(*pairs: tuple[date, float | None, str | None]) -> list[hg.ScoreEntry]:
    return [hg.ScoreEntry(as_of=d, score=s, model=m) for d, s, m in pairs]


MON, TUE = date(2026, 12, 7), date(2026, 12, 8)
FALL = trail((MON, 0.90, MODEL), (TUE, 0.25, MODEL))


def run(pos=None, scores=FALL, px=None, c=None, now=TUE_AFTER_CLOSE):
    return hg.holding_guidance(pos or position(), scores, px or price(), c or ctx(), now)


# ---- 90 -> 25 on session 2, auto vs advisory -----------------------------------------------------------


def test_score_floor_auto_strategy_says_exit():
    g = run()
    assert g.word == "EXIT"
    assert g.rule_id == "score_floor" and g.triggered
    assert g.session_number == 2 and g.sessions_remaining == 13
    assert "35" in g.reason and "25" in g.reason


def test_score_floor_advisory_strategy_is_warning_only():
    g = run(c=ctx(auto=False))
    assert g.word == "MONITOR"  # D2 default: advisory score fall is a warning, not EXIT wording
    assert g.rule_id == "score_floor" and g.triggered
    assert "by itself" in g.reason


def test_score_fall_above_floor_is_only_a_warning_never_exit():
    # 0.90 -> 0.40: a 50 point fall, but above the 0.35 floor. No rule exits on a fall.
    g = run(scores=trail((MON, 0.90, MODEL), (TUE, 0.40, MODEL)))
    assert g.word == "MONITOR"
    assert g.rule_id == "score_decay_warning"


def test_healthy_score_holds():
    g = run(scores=trail((MON, 0.90, MODEL), (TUE, 0.80, MODEL)))
    assert g.word == "HOLD"
    assert g.rule_id == "hold"
    assert g.next_check is not None


# ---- model / version change ----


@pytest.mark.parametrize(
    "later_model, state", [("other_model:v1", "model_changed"), ("swing_classifier:v8", "version_changed")]
)
def test_model_or_version_change_is_not_comparable(later_model, state):
    g = run(scores=trail((MON, 0.90, MODEL), (TUE, 0.40, later_model)))
    assert g.comparable == state
    assert g.model_break_on == TUE
    assert g.word != "EXIT"
    assert g.rule_id != "score_decay_warning"  # no deterioration claimed across models
    assert "not comparable" in " ".join(g.limits)
    assert g.field_states["score_comparable"] == "not_comparable"


def test_floor_still_applies_to_latest_score_under_new_model():
    # Absolute floor reads only the latest score; a model change cannot hide a floor breach.
    g = run(scores=trail((MON, 0.90, MODEL), (TUE, 0.25, "other_model:v1")))
    assert g.word == "EXIT" and g.rule_id == "score_floor"


# ---- stale / missing score ----


def test_missing_score_keeps_price_rules_and_says_so():
    g = run(scores=[])
    assert g.word == "HOLD"
    assert g.field_states["score_latest"] == "missing"
    assert "not available" in " ".join(g.limits)


def test_score_with_none_value_is_missing_not_zero():
    g = run(scores=trail((MON, 0.90, MODEL), (TUE, None, MODEL)))
    assert g.field_states["score_latest"] == "missing"
    assert g.word == "HOLD"  # a missing score must not read as 0 and trigger the floor


def test_stale_score_is_not_used():
    # newest score is 3 Dec; expected session is 8 Dec: 3 sessions behind (> 1 allowed)
    g = run(scores=trail((date(2026, 12, 2), 0.90, MODEL), (date(2026, 12, 3), 0.20, MODEL)))
    assert g.field_states["score_latest"] == "stale"
    assert g.word == "HOLD"  # the stale 0.20 is not acted on


def test_score_one_session_behind_is_still_ok():
    g = run(scores=trail((MON, 0.20, MODEL)))
    assert g.field_states["score_latest"] == "ok"
    assert g.word == "EXIT"


def test_score_dated_after_now_is_ignored():
    g = run(scores=trail((MON, 0.90, MODEL), (date(2026, 12, 9), 0.10, MODEL)))
    assert g.latest_score == 0.90 and g.word == "HOLD"


# ---- legacy metadata ----


def test_legacy_position_without_entry_model_makes_no_comparison_claim():
    g = run(pos=position(entry_model=None), scores=trail((MON, 0.90, None), (TUE, 0.40, MODEL)))
    assert g.field_states["score_entry"] == "legacy"
    assert g.comparable == "unknown"
    assert g.rule_id != "score_decay_warning"
    assert any("legacy" in x for x in g.limits)


def test_no_entry_score_recorded_is_not_rebuilt():
    g = run(pos=position(entry_score=None, entry_model=None), scores=trail((TUE, 0.80, MODEL)))
    assert g.entry_score is None
    assert g.field_states["score_entry"] == "missing"
    assert g.word == "HOLD"


# ---- racing triggers on one candle: fixed order ----


def test_stop_beats_target_beats_time_beats_floor_beats_scale_out():
    # stop and target both "true" (broken levels) and floor breached: stop wins
    p = position(stop_loss=120.0, take_profit=90.0)
    g = run(pos=p, px=price(100.0))
    assert (g.word, g.rule_id) == ("EXIT", "stop")
    # target and floor: target wins
    g = run(pos=position(take_profit=99.0), px=price(99.0))
    assert (g.word, g.rule_id) == ("EXIT", "target")
    # time stop (31 calendar days) and floor: time wins
    late = datetime(2027, 1, 7, 16, 0, tzinfo=IST)
    g = run(
        scores=trail((date(2027, 1, 7), 0.20, MODEL)),
        px=price(99.0, datetime(2027, 1, 7, 15, 29, tzinfo=IST)),
        now=late,
    )
    assert (g.word, g.rule_id) == ("EXIT", "time")
    # floor and scale-out both true: floor (EXIT) beats REDUCE
    g = run(px=price(106.0))
    assert (g.word, g.rule_id) == ("EXIT", "score_floor")


def test_scale_out_reduces_when_no_exit_rule_applies():
    # 200 shares: the sizing rule skips positions under SCALE_OUT_MIN_POSITION_INR
    g = run(pos=position(quantity=200), scores=trail((MON, 0.90, MODEL), (TUE, 0.80, MODEL)), px=price(106.0))
    assert (g.word, g.rule_id) == ("REDUCE", "scale_out")
    assert "100 of 200" in g.reason


def test_scale_out_not_repeated_after_half_is_sold():
    g = run(
        pos=position(quantity=200, scaled_out=True),
        scores=trail((MON, 0.90, MODEL), (TUE, 0.80, MODEL)),
        px=price(106.0),
    )
    assert g.word == "HOLD"


# ---- -1% at expiry -----------------------------------------------------------------------------------------


def test_down_one_percent_on_last_plan_session_is_not_an_exit():
    # session 15 for an entry on 7 Dec 2026 skipping 25 Dec and weekends = 28 Dec
    last = hg.plan_last_session_for(ENTRY_AT, 15)
    assert last == date(2026, 12, 28)
    now = datetime(2026, 12, 28, 16, 0, tzinfo=IST)
    scores = trail((last, 0.80, MODEL))
    g = run(scores=scores, px=price(99.0, datetime(2026, 12, 28, 15, 29, tzinfo=IST)), now=now)
    assert g.session_number == 15 and g.sessions_remaining == 0
    assert g.word == "HOLD"  # 21 calendar days: no time stop; no invented session-15 exit
    assert g.field_states["plan"] == "ok"


# ---- holiday and weekend counting ----


def test_holiday_and_weekend_are_not_sessions():
    entry = datetime(2026, 11, 23, 10, 0, tzinfo=IST)  # Mon; Tue 24 Nov is a listed holiday
    wed = datetime(2026, 11, 25, 16, 0, tzinfo=IST)
    g = run(
        pos=position(entry_at=entry),
        scores=trail((date(2026, 11, 25), 0.80, MODEL)),
        px=price(99.0, datetime(2026, 11, 25, 15, 29, tzinfo=IST)),
        now=wed,
    )
    assert g.session_number == 2
    mon = datetime(2026, 11, 30, 16, 0, tzinfo=IST)  # over a weekend
    g = run(
        pos=position(entry_at=entry),
        scores=trail((date(2026, 11, 30), 0.80, MODEL)),
        px=price(99.0, datetime(2026, 11, 30, 15, 29, tzinfo=IST)),
        now=mon,
    )
    assert g.session_number == 5


# ---- overdue ----


def test_past_last_plan_session_is_overdue_monitor_not_exit():
    now = datetime(2026, 12, 29, 16, 0, tzinfo=IST)  # session 16
    g = run(
        scores=trail((date(2026, 12, 29), 0.80, MODEL)),
        px=price(99.0, datetime(2026, 12, 29, 15, 29, tzinfo=IST)),
        now=now,
    )
    assert g.session_number == 16
    assert g.field_states["plan"] == "overdue"
    assert g.word == "MONITOR" and g.rule_id == "overdue"
    assert "Overdue" in g.reason


# ---- validity gate ----


@pytest.mark.parametrize(
    "px, why",
    [
        (hg.PriceFact(price=None, as_of=None), "missing"),
        (hg.PriceFact(price=0.0, as_of=datetime(2026, 12, 8, 15, 29, tzinfo=IST)), "missing"),
        (hg.PriceFact(price=float("nan"), as_of=datetime(2026, 12, 8, 15, 29, tzinfo=IST)), "missing"),
        (hg.PriceFact(price=99.0, as_of=None), "missing"),
        (hg.PriceFact(price=99.0, as_of=datetime(2026, 12, 4, 15, 29, tzinfo=IST)), "stale"),
    ],
)
def test_bad_price_gives_unavailable_even_when_a_rule_would_exit(px, why):
    g = run(px=px, pos=position(stop_loss=120.0))
    assert g.word == "UNAVAILABLE"
    assert g.rule_id == "validity_gate"
    assert g.field_states["price"] == why


def test_stale_in_session_quote_is_unavailable():
    now = datetime(2026, 12, 8, 12, 0, tzinfo=IST)  # market open
    old = datetime(2026, 12, 8, 10, 0, tzinfo=IST)
    g = run(px=price(99.0, old), now=now)
    assert g.word == "UNAVAILABLE" and g.field_states["price"] == "stale"
    fresh = datetime(2026, 12, 8, 11, 55, tzinfo=IST)
    assert run(px=price(99.0, fresh), now=now).word != "UNAVAILABLE"


def test_exits_switched_off_or_failed_check_is_unavailable():
    assert run(c=ctx(exits_enabled=False)).word == "UNAVAILABLE"
    assert run(c=ctx(exit_check_ok=False)).word == "UNAVAILABLE"


def test_unsupported_strategy_is_unavailable_not_a_guess():
    g = run(c=ctx(supported=False))
    assert g.word == "UNAVAILABLE"
    assert g.field_states["strategy"] == "unsupported"


@pytest.mark.parametrize("bad", [None, 0, -5.0])
def test_bad_entry_price_does_not_crash_or_get_aggressive(bad):
    g = run(pos=position(entry_price=bad), px=price(106.0), scores=trail((TUE, 0.80, MODEL)))
    assert g.word in {"HOLD", "UNAVAILABLE"}


# ---- calendar, next check, shape ----


def test_next_check_in_session_is_the_next_minute_and_after_close_is_next_open():
    c_open = datetime(2026, 12, 8, 12, 0, tzinfo=IST)
    g = run(
        px=price(99.0, datetime(2026, 12, 8, 11, 59, tzinfo=IST)),
        now=c_open,
        scores=trail((MON, 0.80, MODEL)),
    )
    assert g.next_check == datetime(2026, 12, 8, 12, 1, tzinfo=IST)
    g = run()
    assert g.next_check == datetime(2026, 12, 9, 9, 15, tzinfo=IST)


def test_friday_after_close_next_check_is_monday_open():
    fri = datetime(2026, 12, 11, 16, 0, tzinfo=IST)
    g = run(
        px=price(99.0, datetime(2026, 12, 11, 15, 29, tzinfo=IST)),
        now=fri,
        scores=trail((date(2026, 12, 11), 0.8, MODEL)),
    )
    assert g.next_check == datetime(2026, 12, 14, 9, 15, tzinfo=IST)


def test_to_dict_has_the_contract_keys_and_is_json_safe():
    import json

    d = run().to_dict()
    for key in (
        "word",
        "rule",
        "reason",
        "session_number",
        "sessions_remaining",
        "plan_last_session",
        "next_check",
        "field_states",
        "comparable",
        "limits",
        "precedence_checked",
    ):
        assert key in d
    assert d["precedence_checked"] == ["stop", "target", "time", "score_floor", "scale_out"]
    json.dumps(d)


def test_pure_inputs_are_not_mutated_and_result_is_repeatable():
    trail_in = list(FALL)
    pos = position()
    a, b = run(pos=pos, scores=trail_in), run(pos=pos, scores=trail_in)
    assert a == b
    assert trail_in == FALL
    assert replace(pos) == pos


def test_defaults_are_named_constants():
    assert hg.DEFAULT_PLAN_SESSIONS == 15  # D3/D5
    assert hg.SCORE_MAX_SESSIONS_BEHIND == 1  # D4
    assert hg.ADVISORY_SCORE_FLOOR_WORD == "MONITOR"  # D2
    assert hg.PRICE_MAX_AGE_IN_SESSION_MINUTES == 30  # D4
    assert hg.OVERDUE_WORD == "MONITOR"  # D5
    assert hg.COMPARE_ACROSS_VERSIONS is False


# ---- review fixes: advisory / other book / staged brain / timestamps ----


@pytest.mark.parametrize(
    "pos_kw, px, rule",
    [({"stop_loss": 120.0}, 100.0, "stop"), ({"take_profit": 99.0}, 99.0, "target")],
)
def test_advisory_stop_and_target_wording_is_alert_only(pos_kw, px, rule):
    g = run(pos=position(**pos_kw), px=price(px), c=ctx(auto=False))
    assert (g.word, g.rule_id) == ("EXIT", rule)
    assert "alert-only" in g.reason and "You decide" in g.reason
    assert "sells the position" not in g.reason
    auto = run(pos=position(**pos_kw), px=price(px))
    assert "strategy sells the position" in auto.reason


def test_advisory_time_wording_is_alert_only():
    late = datetime(2027, 1, 7, 16, 0, tzinfo=IST)
    px = price(99.0, datetime(2027, 1, 7, 15, 29, tzinfo=IST))
    g = run(scores=trail((date(2027, 1, 7), 0.8, MODEL)), px=px, c=ctx(auto=False), now=late)
    assert g.rule_id == "time" and "alert-only" in g.reason


@pytest.mark.parametrize("c", [ctx(auto=False), ctx(other_book=True)])
def test_advisory_or_other_book_scale_out_is_a_hint_not_reduce(c):
    g = run(
        pos=position(quantity=200), scores=trail((MON, 0.90, MODEL), (TUE, 0.80, MODEL)), px=price(106.0), c=c
    )
    assert g.word == "MONITOR" and g.rule_id == "scale_out"
    assert "you may sell half" in g.reason


def test_advisory_floor_warning_is_not_hidden_by_scale_out_hint():
    g = run(pos=position(quantity=200), px=price(106.0), c=ctx(auto=False))
    assert (g.word, g.rule_id) == ("MONITOR", "score_floor")


def test_other_book_floor_does_not_exit():
    g = run(c=ctx(other_book=True))
    assert (g.word, g.rule_id) == ("MONITOR", "score_floor")


def test_staged_brain_floor_does_not_exit():
    g = run(c=ctx(score_floor_exits=False))
    assert g.word == "MONITOR" and g.rule_id == "score_floor"


def test_after_close_quote_from_before_the_close_is_stale():
    g = run(px=price(99.0, datetime(2026, 12, 8, 14, 0, tzinfo=IST)))
    assert g.word == "UNAVAILABLE" and g.field_states["price"] == "stale"


def test_naive_timestamps_are_unavailable():
    naive_now = datetime(2026, 12, 8, 16, 0)
    g = run(now=naive_now)
    assert g.word == "UNAVAILABLE" and g.field_states["timestamps"] == "bad_timestamp"
    g = run(pos=position(entry_at=datetime(2026, 12, 7, 10, 0)))
    assert g.word == "UNAVAILABLE" and g.to_dict()["plan_last_session"] is None
