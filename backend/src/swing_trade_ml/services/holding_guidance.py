"""Holding guidance: one plain answer for one open position (issue #381, slice S1: the pure core).

A READ-ONLY view over the rules the app already runs. It never invents an exit rule and never changes
one: stop, target and time come from `execution.exit_reason_for`; the score floor from
`exit_policy.exit_confidence_for` (the caller passes the value); the half-out from
`exit_policy.scale_out_quantity`; the entry-relative score warning from
`execution.confidence_decay_status`; the running read from `execution.position_action`; the session
count from `held_read.day_number`; the plan's last day from `holdings_health.plan_last_day`; the
"is the data current" days from `core.market_session` / `core.bar_freshness.expected_session`.

Pure: no database, no I/O, no clock reads. `now` is passed in. Scores are 0-1, as stored.

Order, first applicable wins:
    validity gate -> stop -> target -> time -> score floor (auto) -> scale-out -> score floor (advisory)
    -> entry-relative score warning -> overdue -> running read -> HOLD
Bad, missing or stale data can only turn the word into UNAVAILABLE or switch off the score rules; it never
produces a more aggressive word. A score FALL relative to entry is a warning (MONITOR) only: no stored
policy sells on it today.

Open owner decisions D1-D10 are NOT settled; each default below is the design's PROPOSAL, kept as a named
constant so it can change in one place.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import Any

from swing_trade_ml.core import market_session as ms
from swing_trade_ml.core.bar_freshness import expected_session
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.enums import ExitReason
from swing_trade_ml.services.execution import (
    confidence_decay_status,
    exit_reason_for,
    position_action,
)
from swing_trade_ml.services.exit_policy import ExitPolicy, scale_out_quantity
from swing_trade_ml.services.held_read import TRADE_LIMIT_TRADING_DAYS, day_number
from swing_trade_ml.services.holdings_health import PLAN_TRADING_DAYS, plan_last_day
from swing_trade_ml.services.score_history import model_name_of

# ---- Proposed defaults for the open owner decisions (design section 6) ------------------------------------
#: D3/D5: the headline "how long" is the 15-trading-day plan; the entry day is session 1 (`day_number`).
DEFAULT_PLAN_SESSIONS = TRADE_LIMIT_TRADING_DAYS
#: D4: a score may be at most this many sessions behind the newest finished session before it is "stale".
SCORE_MAX_SESSIONS_BEHIND = 1
#: D4: during market hours a quote older than this is stale; outside hours it must be from the last finished
#: session or later.
PRICE_MAX_AGE_IN_SESSION_MINUTES = 30
#: D4: outside hours the quote must be from the last finished session's close, within this tolerance.
PRICE_AFTER_CLOSE_TOLERANCE_MINUTES = 15
#: D2: an advisory (alert-only) strategy whose score is at or below its floor shows a warning word, not EXIT.
ADVISORY_SCORE_FLOOR_WORD = "MONITOR"
#: D5: a position past its last plan session is flagged overdue with this word. No exit rule exists for it.
OVERDUE_WORD = "MONITOR"
#: D1: guidance describes the existing absolute floor only; no new score-aware exit is defined here.
#: Comparable scores need the same model AND version (acceptance case "model/version change").
COMPARE_ACROSS_VERSIONS = False
#: How often the exit check runs inside the session (the intraday sweep is about once a minute).
EXIT_CHECK_INTERVAL_MINUTES = 1
#: D8/D10 are not used by S1 (no alerts, no net-of-cost return here).

RULE_VERSION = "v1"
PRECEDENCE = ["stop", "target", "time", "score_floor", "scale_out"]

EXIT, REDUCE, MONITOR, HOLD, UNAVAILABLE = "EXIT", "REDUCE", "MONITOR", "HOLD", "UNAVAILABLE"

_RULE_NAMES = {
    "validity_gate": "Data check",
    "stop": "Stop-loss",
    "target": "Profit target",
    "time": "Time limit",
    "score_floor": "Strategy exit rule (score floor)",
    "scale_out": "Sell half at the first target",
    "score_decay_warning": "Score weakening warning",
    "overdue": "Past the planned last session",
    "position_read": "Running read of the score",
    "hold": "No rule has triggered",
}
_EXIT_REASON_RULE = {
    ExitReason.STOP_LOSS_HIT: "stop",
    ExitReason.TARGET_HIT: "target",
    ExitReason.TIME_STOP: "time",
}


# ---- Inputs -----------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class PositionFacts:
    entry_at: datetime  # timezone-aware
    entry_price: float | None
    quantity: int
    stop_loss: float | None
    take_profit: float | None
    scaled_out: bool = False
    entry_score: float | None = None  # 0-1, as recorded at the fill
    entry_model: str | None = None  # "name:version" of the model that produced entry_score, if recorded


@dataclass(frozen=True)
class ScoreEntry:
    as_of: date  # the input date the score was computed for
    score: float | None
    model: str | None  # "name:version"


@dataclass(frozen=True)
class PriceFact:
    price: float | None
    as_of: datetime | None  # quote time, timezone-aware


@dataclass(frozen=True)
class GuidanceContext:
    policy: ExitPolicy
    exit_confidence: float  # `exit_confidence_for(strategy)`
    #: True: the strategy places its own exit orders (auto); False: advisory, it only sends alerts.
    auto: bool
    #: True for a position in another book than the broker's mode: check_exits skips scale-out and orders
    #: for it (it only alerts), so guidance must not say REDUCE/sell-by-itself for it. Treated like advisory.
    other_book: bool = False
    #: Callers set True ONLY for ml_swing-type strategies, the only ones whose probability <= exit level emits
    #: an EXIT signal that is acted on (ml_swing.py). Staged Brain strategies do not exit on the floor.
    score_floor_exits: bool = False
    min_confidence: float | None = None  # buy bar; None = the app's current one
    plan_sessions: int = DEFAULT_PLAN_SESSIONS
    exits_enabled: bool = True  # system_state.exits_enabled
    exit_check_ok: bool = True  # `sell_labels.exit_check_health`
    supported: bool = True  # False: a book/strategy type with no rule set (e.g. long-term value)


# ---- Output -----------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Guidance:
    word: str
    rule_id: str
    triggered: bool
    reason: str
    session_number: int
    sessions_remaining: int
    plan_sessions: int
    plan_last_session: date | None
    next_check: datetime | None
    next_check_kind: str
    entry_score: float | None
    latest_score: float | None
    comparable: str  # same_model | model_changed | version_changed | unknown | missing
    model_break_on: date | None
    #: price, score_entry, score_latest, score_comparable, plan, strategy -> ok|stale|missing|legacy|
    #: unsupported|overdue|not_comparable
    field_states: dict[str, str] = field(default_factory=dict)
    limits: tuple[str, ...] = ()

    @property
    def rule_name(self) -> str:
        return _RULE_NAMES[self.rule_id]

    def to_dict(self) -> dict[str, Any]:
        return {
            "word": self.word,
            "rule": {
                "id": self.rule_id,
                "name": self.rule_name,
                "policy_version": RULE_VERSION,
                "triggered": self.triggered,
            },
            "precedence_checked": list(PRECEDENCE),
            "reason": self.reason,
            "session_number": self.session_number,
            "sessions_remaining": self.sessions_remaining,
            "plan_sessions": self.plan_sessions,
            "plan_last_session": self.plan_last_session.isoformat() if self.plan_last_session else None,
            "next_check": self.next_check.isoformat() if self.next_check else None,
            "next_check_kind": self.next_check_kind,
            "entry_score": self.entry_score,
            "latest_score": self.latest_score,
            "comparable": self.comparable,
            "model_break_on": self.model_break_on.isoformat() if self.model_break_on else None,
            "field_states": dict(self.field_states),
            "limits": list(self.limits),
        }


# ---- Small pure helpers -----------------------------------------------------------------------------------
def plan_last_session_for(entry_at: datetime, plan_sessions: int) -> date:
    """Last session of the plan (session 1 = the entry day, or the next trading day)."""
    if plan_sessions == PLAN_TRADING_DAYS:
        return plan_last_day(entry_at)  # the existing function, for the standard plan
    d = entry_at.astimezone(ms.IST).date()
    if not ms.is_trading_day(d):
        d = ms.next_trading_day(d)
    for _ in range(max(plan_sessions, 1) - 1):
        d = ms.next_trading_day(d)
    return d


def _valid_price(p: float | None) -> bool:
    return p is not None and math.isfinite(p) and p > 0


def _valid_score(s: float | None) -> bool:
    return s is not None and math.isfinite(s) and 0.0 <= s <= 1.0


def _pct(score: float) -> str:
    return f"{score * 100:.0f}"


def _price_state(px: PriceFact, now: datetime) -> str:
    if not _valid_price(px.price) or px.as_of is None or px.as_of.tzinfo is None:
        return "missing"
    if px.as_of > now + timedelta(minutes=1):
        return "stale"  # a quote from the future cannot be trusted
    if ms.is_open(now):
        fresh = px.as_of.astimezone(ms.IST).date() == now.astimezone(ms.IST).date() and (
            now - px.as_of <= timedelta(minutes=PRICE_MAX_AGE_IN_SESSION_MINUTES)
        )
        return "ok" if fresh else "stale"
    close = datetime.combine(expected_session(now), settings.market_close, tzinfo=ms.IST)
    return "ok" if px.as_of >= close - timedelta(minutes=PRICE_AFTER_CLOSE_TOLERANCE_MINUTES) else "stale"


def _score_state(latest: ScoreEntry | None, now: datetime) -> str:
    if latest is None or not _valid_score(latest.score):
        return "missing"
    expected = expected_session(now)
    behind = 0 if latest.as_of >= expected else ms.trading_days_between(latest.as_of, expected)
    return "ok" if behind <= SCORE_MAX_SESSIONS_BEHIND else "stale"


def _latest_entry(scores: list[ScoreEntry], today: date) -> ScoreEntry | None:
    """Newest score on or before today (never a later-dated one: no look-ahead)."""
    usable = [s for s in scores if s.as_of <= today]
    return max(usable, key=lambda s: s.as_of) if usable else None


def _comparable(entry_model: str | None, latest: ScoreEntry | None, trail: list[ScoreEntry], today: date):
    """(state, break date). No fall is claimed across models, versions or an unrecorded entry model."""
    if latest is None or latest.model is None:
        return "missing", None
    if not entry_model:
        return "unknown", None
    if COMPARE_ACROSS_VERSIONS:
        same = model_name_of(entry_model) == model_name_of(latest.model)
    else:
        same = entry_model == latest.model
    if same:
        return "same_model", None
    state = (
        "model_changed" if model_name_of(entry_model) != model_name_of(latest.model) else "version_changed"
    )
    first_break = min(
        (s.as_of for s in trail if s.as_of <= today and s.model and s.model != entry_model),
        default=None,
    )
    return state, first_break


def _next_check(now: datetime) -> datetime:
    if ms.is_open(now):
        return now.replace(second=0, microsecond=0) + timedelta(minutes=EXIT_CHECK_INTERVAL_MINUTES)
    local = now.astimezone(ms.IST)
    day = local.date()
    if not (ms.is_trading_day(day) and local.time() < settings.market_open):
        day = ms.next_trading_day(day)
    return datetime.combine(day, settings.market_open, tzinfo=ms.IST)


# ---- The function -----------------------------------------------------------------------------------------
def holding_guidance(
    position: PositionFacts,
    scores: list[ScoreEntry],
    price: PriceFact,
    ctx: GuidanceContext,
    now: datetime,
) -> Guidance:
    if now.tzinfo is None or position.entry_at.tzinfo is None:
        return Guidance(
            word=UNAVAILABLE,
            rule_id="validity_gate",
            triggered=False,
            reason="A timestamp has no timezone, so no guidance is given.",
            session_number=0,
            sessions_remaining=0,
            plan_sessions=ctx.plan_sessions,
            plan_last_session=None,
            next_check=None,
            next_check_kind="exit_check",
            entry_score=None,
            latest_score=None,
            comparable="missing",
            model_break_on=None,
            field_states={"timestamps": "bad_timestamp"},
            limits=("bad timestamp: entry time or now has no timezone",),
        )
    today = now.astimezone(ms.IST).date()
    session = day_number(position.entry_at, today)
    plan = ctx.plan_sessions
    last_session = plan_last_session_for(position.entry_at, plan)
    overdue = session > plan

    latest = _latest_entry(scores, today)
    score_state = _score_state(latest, now)
    score_ok = score_state == "ok"
    latest_score = latest.score if latest is not None and _valid_score(latest.score) else None
    usable_score = latest_score if score_ok else None

    cmp_state, break_on = _comparable(position.entry_model, latest, scores, today)
    comparable_now = cmp_state == "same_model"

    entry_score = position.entry_score if _valid_score(position.entry_score) else None
    if entry_score is None:
        entry_state = "missing"
    elif not position.entry_model:
        entry_state = "legacy"
    else:
        entry_state = "ok"

    price_state = _price_state(price, now)
    states = {
        "price": price_state,
        "score_entry": entry_state,
        "score_latest": score_state,
        "score_comparable": {"same_model": "ok", "missing": "missing", "unknown": "legacy"}.get(
            cmp_state, "not_comparable"
        ),
        "plan": "overdue" if overdue else "ok",
        "strategy": "ok" if ctx.supported else "unsupported",
    }

    limits: list[str] = []
    if entry_state == "legacy":
        limits.append(
            "legacy position: the model behind the entry score was not recorded, so it is unverified"
        )
    if entry_state == "missing":
        limits.append("legacy position: the score at purchase was not recorded")
    if cmp_state in ("model_changed", "version_changed"):
        when = f" on {break_on:%d %b}" if break_on else ""
        limits.append(
            f"The score model changed{when}. Scores before and after are not comparable, "
            "so no score fall is claimed."
        )
    if cmp_state == "unknown" and entry_state != "missing":
        limits.append("The entry score cannot be compared with today's: its model is not recorded.")
    if score_state in ("missing", "stale"):
        limits.append(
            "Today's score is not available yet, so no score-based advice is given. Price rules still apply."
        )
    warning = ms.calendar_warning(today)
    if warning:
        limits.append(warning)

    def make(word: str, rule: str, triggered: bool, reason: str) -> Guidance:
        return Guidance(
            word=word,
            rule_id=rule,
            triggered=triggered,
            reason=reason,
            session_number=session,
            sessions_remaining=max(plan - session, 0),
            plan_sessions=plan,
            plan_last_session=last_session,
            next_check=_next_check(now),
            next_check_kind="exit_check",
            entry_score=entry_score,
            latest_score=latest_score,
            comparable=cmp_state,
            model_break_on=break_on,
            field_states=dict(states),
            limits=tuple(limits),
        )

    # 1. Validity gate: bad data never gives a more aggressive word.
    if not ctx.supported:
        return make(
            UNAVAILABLE,
            "validity_gate",
            False,
            "No exit rules are defined for this kind of holding, so no guidance is given.",
        )
    if not ctx.exits_enabled:
        return make(
            UNAVAILABLE, "validity_gate", False, "Exit checks are switched off, so no guidance is given."
        )
    if not ctx.exit_check_ok:
        return make(
            UNAVAILABLE, "validity_gate", False, "The last exit check failed, so no guidance is given."
        )
    if price_state != "ok":
        what = "is not available" if price_state == "missing" else "is out of date"
        return make(UNAVAILABLE, "validity_gate", False, f"The latest price {what}, so no guidance is given.")
    px = float(price.price)
    acts = ctx.auto and not ctx.other_book  # this position's exits are really placed by the bot

    # 2. Stop, target, time: the existing pure function, one source of truth (duck-typed position).
    facts = SimpleNamespace(
        stop_loss=position.stop_loss, take_profit=position.take_profit, entry_at=position.entry_at
    )
    reason = exit_reason_for(facts, px, ctx.policy, now)
    if reason is not None:
        rule = _EXIT_REASON_RULE[reason]
        what = {
            "stop": f"Price {px:.2f} is at or below the stop-loss ({position.stop_loss}).",
            "target": f"Price {px:.2f} has reached the profit target ({position.take_profit}).",
            "time": f"Held {ctx.policy.time_stop_days} calendar days or more: the time limit is reached.",
        }[rule]
        if acts:
            text = f"{what} The strategy sells the position at the next permitted order time."
        else:
            text = f"{what} This is alert-only: an alert is sent and nothing sells by itself. You decide."
        return make(EXIT, rule, True, text)

    # 3. Score floor (absolute; the only score-based sell that exists). Reads the latest fresh score only.
    floor_hit = usable_score is not None and usable_score <= ctx.exit_confidence
    if floor_hit and acts and ctx.score_floor_exits:
        return make(
            EXIT,
            "score_floor",
            True,
            f"Latest score {_pct(usable_score)} is at or below this strategy's exit level "
            f"({_pct(ctx.exit_confidence)}). The strategy sells on this. Suggested: EXIT at the next "
            "permitted order time.",
        )

    # 4. Scale-out: half out at the first target (the existing sizing function). Only auto positions in the
    # broker's own book are scaled (check_exits skips the rest), so others get a hint at most.
    sell = 0
    if _valid_price(position.entry_price) and position.quantity:
        sell = scale_out_quantity(
            ctx.policy,
            entry_price=float(position.entry_price),
            price=px,
            quantity=position.quantity,
            already_scaled_out=position.scaled_out,
        )
    if sell > 0 and acts:
        return make(
            REDUCE,
            "scale_out",
            True,
            f"Price has reached the first target (+{ctx.policy.scale_out_at_pct:.0%}). "
            "The plan is to sell half "
            f"({sell} of {position.quantity} shares) and let the rest run.",
        )

    if floor_hit:  # nothing sells on the score here: advisory, other book, or a strategy with no score rule
        return make(
            ADVISORY_SCORE_FLOOR_WORD,
            "score_floor",
            True,
            f"Latest score {_pct(usable_score)} is at or below the exit level ({_pct(ctx.exit_confidence)}). "
            "Nothing sells on the score by itself here. Suggested: consider selling.",
        )

    if sell > 0:  # advisory hint only
        return make(
            MONITOR,
            "scale_out",
            True,
            f"Price has reached the first target (+{ctx.policy.scale_out_at_pct:.0%}). This is alert-only: "
            f"you may sell half ({sell} of {position.quantity} shares) and let the rest run.",
        )

    # 5. Entry-relative score fall: a warning only, and only between comparable scores.
    if (
        usable_score is not None
        and comparable_now
        and entry_score is not None
        and confidence_decay_status(
            entry_score, usable_score, ctx.exit_confidence, False, min_confidence=ctx.min_confidence
        )
        == "alert"
    ):
        return make(
            MONITOR,
            "score_decay_warning",
            True,
            f"Score fell from {_pct(entry_score)} when bought to {_pct(usable_score)} (same model). "
            "This is recorded as a warning; no rule sells on a score fall by itself.",
        )

    # 6. Past the planned last session: flag it. No exit rule exists for this, so it is never EXIT.
    if overdue:
        return make(
            OVERDUE_WORD,
            "overdue",
            True,
            f"Overdue: past the planned last session (session {session} of {plan}, last allowed "
            f"{last_session:%d %b}). No rule sells on this by itself; the time limit and stop still apply.",
        )

    # 7. Running read (existing wording), only on a fresh score and a comparable entry score.
    code, label = position_action(
        entry_score if comparable_now else None,
        usable_score,
        False,
        session,
        plan,
        ctx.exit_confidence,
        min_confidence=ctx.min_confidence,
    )
    if code in ("alert", "weak", "dip"):
        return make(MONITOR, "position_read", False, label)
    return make(HOLD, "hold", False, label)
