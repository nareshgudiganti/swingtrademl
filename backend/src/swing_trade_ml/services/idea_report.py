"""Portfolio-page report: every brain idea that reached a word (WATCH, TRADE, ...), how long ago, with what
score, and what happened since.

Read-only and display-only. It reads the brain's stored decisions (brain_decisions + brain_runs) and writes
nothing; no new table. The logic is pure (`build_rows`, `summarise`, `apply_filters`) so it is tested without
a database; `load_observations` is the one DB read.

One row = one "entry": the first session in an unbroken stretch where a stock carried the same word. Cyient
shown as WATCH on 7, 8, 9 and 10 Nov is ONE row dated 7 Nov (still WATCH, 3 days done), not four. If the
word changes or the stock drops out of the list, a later return to a word starts a new row.

The trial seal (services/trial_seal.py) applies: for entries on or after the seal date, no return, outcome,
best/worst move or hit rate is returned. A sealed row shows only calendar facts (entry day, days done, days
left, scores). Its status stays "tracking" until the horizon has passed, so "finished early" cannot leak a
target or stop hit. Filters on results (outcome) never match sealed rows.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from swing_trade_ml.core.market_session import is_trading_day
from swing_trade_ml.services import recommendation_status, trial_seal

IST = ZoneInfo("Asia/Kolkata")

WORDS = ("TRADE", "WATCH", "WAIT", "AVOID")
OUTCOMES = ("target", "stop", "timeout", "open")
# (label, low, high) on the 0-100 score; high is exclusive except the last band.
SCORE_BANDS: tuple[tuple[str, float, float], ...] = (
    ("90+", 90, 101),
    ("80-90", 80, 90),
    ("70-80", 70, 80),
    ("60-70", 60, 70),
    ("below 60", 0, 60),
)
MAX_DAYS = 400


@dataclass(frozen=True)
class Obs:
    """One stock's decision in one nightly session."""

    symbol: str
    day: date  # the session's IST day
    word: str
    score: int | None  # 0-100, only when the stored confidence is a real score
    horizon_days: int
    regime: str | None  # the run's banner: NORMAL / DEFENSIVE / NO_NEW_TRADES
    outcome: str | None  # stored grade: target / stop / timeout
    outcome_return: float | None
    max_up: float | None
    max_down: float | None
    resolved_on: date | None
    # The unrounded 0-100 score: bands use this, `score` (rounded) is for display only.
    raw_score: float | None = None
    # The owner's later overrule (its own fields; never changes `word`, the word saved at signal time).
    overruled_word: str | None = None
    overruled_at: datetime | None = None
    overrule_reason: str | None = None
    # #697: the score's own horizon and the read-time recommendation status (a dict, the API contract's
    # `recommendation`). None = not classified, which is shown as a research experiment (the cautious read).
    prediction_horizon_days: int | None = None
    recommendation: dict | None = None
    # M2: what the brain stored with the decision (never re-derived): its model and its WHY lines.
    model_version: str | None = None
    why: tuple[str, ...] = ()


def band_of(score: float | None) -> str | None:
    if score is None:
        return None
    for label, lo, hi in SCORE_BANDS:
        if lo <= score < hi:
            return label
    return None


def trading_days_between(start: date, end: date) -> int:
    """Trading days after `start`, up to and including `end`."""
    n, d = 0, start
    while d < end:
        d += timedelta(days=1)
        if is_trading_day(d):
            n += 1
    return n


def build_rows(obs: Iterable[Obs], sessions: Sequence[date]) -> list[dict]:
    """Entries (see module doc), newest first. `sessions` = every session day in the range, ascending."""
    if not sessions:
        return []
    last_day = sessions[-1]
    by_symbol: dict[str, dict[date, Obs]] = {}
    for o in obs:
        by_symbol.setdefault(o.symbol, {})[o.day] = o
    rows: list[dict] = []
    for days in by_symbol.values():
        latest = days[max(days)]
        prev_word: str | None = None
        entry: Obs | None = None
        streak_end: date | None = None
        entries: list[tuple[Obs, date, Obs | None]] = []
        overrule: Obs | None = None
        for day in sessions:
            o = days.get(day)
            if o is None:
                prev_word = None
                continue
            if o.word != prev_word:
                if entry is not None and streak_end is not None:
                    entries.append((entry, streak_end, overrule))
                entry = o
                overrule = None
            if overrule is None and o.overruled_word:
                overrule = o  # the first overrule within this stretch
            streak_end = day
            prev_word = o.word
        if entry is not None and streak_end is not None:
            entries.append((entry, streak_end, overrule))
        for first, end, over in entries:
            rows.append(_row(first, end, latest, last_day, over))
    rows.sort(key=lambda r: (r["entry_day"], r["symbol"]), reverse=True)
    return rows


def _row(first: Obs, streak_end: date, latest: Obs, last_day: date, overrule: Obs | None = None) -> dict:
    done = trading_days_between(first.day, last_day)
    sealed = trial_seal.is_sealed_day(first.day)
    horizon_over = done >= first.horizon_days
    graded = first.outcome is not None
    if graded and (horizon_over or not sealed):
        status = "finished"
    elif horizon_over:
        status = "due"  # horizon has passed, the nightly grading has not written the result yet
    else:
        status = "tracking"
    row = {
        "symbol": first.symbol,
        "word": first.word,
        "entry_day": first.day.isoformat(),
        "entry_score": first.score,
        "score_band": band_of(first.raw_score if first.raw_score is not None else first.score),
        "latest_score": latest.score,
        "latest_word": latest.word,
        "still_this_word": streak_end == last_day and latest.word == first.word,
        "horizon_days": first.horizon_days,
        "plan_horizon_days": first.horizon_days,
        "prediction_horizon_days": first.prediction_horizon_days,
        "recommendation": first.recommendation or recommendation_status.unclassified().as_dict(),
        # The model and WHY lines as saved with the first day's decision. None = not recorded.
        "entry_model_version": first.model_version,
        "entry_why": list(first.why) if first.why else None,
        "days_done": min(done, first.horizon_days),
        "days_left": max(0, first.horizon_days - done),
        "regime": first.regime,
        "overruled_word": overrule.overruled_word if overrule else None,
        "overruled_at": (
            overrule.overruled_at.astimezone(IST).isoformat() if overrule and overrule.overruled_at else None
        ),
        "overrule_reason": overrule.overrule_reason if overrule else None,
        "status": status,
        "sealed": sealed,
        "outcome": None,
        "return_pct": None,
        "best_pct": None,
        "worst_pct": None,
        "result_days": None,
    }
    if not sealed and graded:
        row.update(
            outcome=first.outcome,
            return_pct=None if first.outcome_return is None else round(first.outcome_return * 100, 2),
            best_pct=None if first.max_up is None else round(first.max_up * 100, 2),
            worst_pct=None if first.max_down is None else round(first.max_down * 100, 2),
            result_days=_result_days(first),
        )
    return row


def _result_days(first: Obs) -> int | None:
    if first.resolved_on is None:
        return None
    return trading_days_between(first.day, first.resolved_on)


def apply_filters(
    rows: Sequence[dict],
    *,
    words: Sequence[str] = (),
    bands: Sequence[str] = (),
    horizons: Sequence[int] = (),
    regimes: Sequence[str] = (),
    outcomes: Sequence[str] = (),
    current_only: bool = False,
    only_symbols: Collection[str] | None = None,
) -> list[dict]:
    """Every filter is "any of"; an empty one does not filter. Outcome filters never match a sealed row.

    `only_symbols` (None = every stock) keeps just those stocks: the ones we hold or have held and sold."""
    out = []
    for r in rows:
        if only_symbols is not None and r["symbol"].upper() not in only_symbols:
            continue
        if words and r["word"] not in words:
            continue
        if bands and r["score_band"] not in bands:
            continue
        if horizons and r["horizon_days"] not in horizons:
            continue
        if regimes and r["regime"] not in regimes:
            continue
        if current_only and not r["still_this_word"]:
            continue
        if outcomes:
            if r["sealed"]:
                continue
            kind = r["outcome"] if r["outcome"] is not None else "open"
            if kind not in outcomes:
                continue
        out.append(r)
    return out


def summarise(rows: Sequence[dict]) -> dict:
    """Counts always; results only over rows that are not sealed. Never a rate over sealed rows."""
    counts = Counter(r["status"] for r in rows)
    open_unsealed = [r for r in rows if not r["sealed"]]
    graded = [r for r in open_unsealed if r["outcome"] is not None]
    returns = [r["return_pct"] for r in graded if r["return_pct"] is not None]
    by_outcome = Counter(r["outcome"] for r in graded)
    return {
        "ideas": len(rows),
        "tracking": counts.get("tracking", 0),
        "due": counts.get("due", 0),
        "finished": counts.get("finished", 0),
        "still_this_word": sum(1 for r in rows if r["still_this_word"]),
        "sealed_ideas": sum(1 for r in rows if r["sealed"]),
        "results": {
            "ideas": len(graded),
            "target": by_outcome.get("target", 0),
            "stop": by_outcome.get("stop", 0),
            "timeout": by_outcome.get("timeout", 0),
            "avg_return_pct": round(sum(returns) / len(returns), 2) if returns else None,
        },
    }


def _score_of(d) -> int | None:
    """A 0-100 score only when the stored confidence is a real score (not some other opinion's confidence)."""
    if not d.score_source or d.confidence is None:
        return None
    return round(d.confidence * 100)


def _raw_score_of(d) -> float | None:
    """The same rule as `_score_of`, but unrounded (used only to pick the score band)."""
    if not d.score_source or d.confidence is None:
        return None
    return d.confidence * 100


def load_observations(db, start: date, end: date, book: str) -> tuple[list[Obs], list[date]]:
    """Idea decisions of live nightly runs in [start, end] (IST days); a later run of the same day wins."""
    from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
    from swing_trade_ml.services.brain_score_trail import model_from_reasons

    lo = datetime.combine(start, time(0, 0), tzinfo=IST)
    hi = datetime.combine(end + timedelta(days=1), time(0, 0), tzinfo=IST)
    runs = db.execute(
        select(BrainRun)
        .where(
            BrainRun.kind == "nightly",
            BrainRun.live.is_(True),
            BrainRun.status == "done",
            BrainRun.book == book,
            BrainRun.as_of >= lo,
            BrainRun.as_of < hi,
        )
        .order_by(BrainRun.started_at.asc())
    ).scalars()
    latest: dict[date, BrainRun] = {}
    for r in runs:
        latest[r.as_of.astimezone(IST).date()] = r
    obs: list[Obs] = []
    for day, run in sorted(latest.items()):
        decisions = db.execute(
            select(BrainDecision).where(BrainDecision.run_id == run.id, BrainDecision.kind == "idea")
        ).scalars()
        for d in decisions:
            obs.append(
                Obs(
                    symbol=d.symbol,
                    day=day,
                    word=d.word,  # the word saved at signal time; an overrule is shown separately
                    score=_score_of(d),
                    horizon_days=d.horizon_days,
                    regime=run.banner_mode,
                    outcome=d.outcome,
                    outcome_return=d.outcome_return,
                    max_up=d.max_up,
                    max_down=d.max_down,
                    resolved_on=d.resolved_on,
                    raw_score=_raw_score_of(d),
                    overruled_word=d.overruled_word,
                    overruled_at=d.overruled_at,
                    overrule_reason=d.overrule_reason,
                    prediction_horizon_days=d.prediction_horizon_days,
                    recommendation=recommendation_status.classify_in_run(d, run).as_dict(),
                    model_version=d.model_version or model_from_reasons(d.reasons),
                    why=tuple(str(x) for x in (d.reasons or []) if isinstance(x, str)),
                )
            )
    return obs, sorted(latest)


def groww_user_ids(db, principal) -> list[int]:
    """Whose Groww Tracker counts as "ours": only owner accounts named in REAL_ACCOUNT_USERS.

    The tracker holds a person's own real shares, so it follows the same privacy rule as My Holdings.
    A signed-in account counts only if it may see the real account; the shared API key (the owner's
    scripts) counts every REAL_ACCOUNT_USERS owner. Anyone else gets an empty list.
    """
    from swing_trade_ml.core.config import settings
    from swing_trade_ml.db.models.session import User

    if principal is None or not principal.can_see_real_account:
        return []
    if principal.user is not None:
        return [principal.user.id]
    allowed = {n.strip().lower() for n in settings.REAL_ACCOUNT_USERS.split(",") if n.strip()}
    if not allowed:
        return []
    rows = db.execute(select(User.id).where(User.role == "owner", func.lower(User.username).in_(allowed)))
    return [int(i) for i in rows.scalars()]


def held_or_sold_symbols(db, mode: str, groww_user_ids: Sequence[int] = ()) -> set[str]:
    """Upper-case symbols we hold or sold: every position in this trading mode (open or closed),
    plus, for the given users only, Groww Tracker stocks they currently hold (the shared
    `is_currently_held_clause`: held in Groww, or a hand-entered row with a buy price) or sold
    (Sold records). A stock Groww shows as no longer held counts only if it was sold."""
    from swing_trade_ml.db.models.market import Instrument
    from swing_trade_ml.db.models.trading import Position
    from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem, UserWatchlistSale
    from swing_trade_ml.services.groww.apply import is_currently_held_clause

    rows = db.execute(
        select(Instrument.tradingsymbol)
        .join(Position, Position.instrument_id == Instrument.id)
        .where(Position.mode == mode)
        .distinct()
    ).scalars()
    out = {str(sym).upper() for sym in rows}
    if groww_user_ids:
        ids = list(groww_user_ids)
        held = db.execute(
            select(UserWatchlistItem.symbol).where(
                UserWatchlistItem.user_id.in_(ids),
                UserWatchlistItem.removed_at.is_(None),
                is_currently_held_clause(),
            )
        ).scalars()
        sold = db.execute(
            select(UserWatchlistSale.symbol).where(UserWatchlistSale.user_id.in_(ids))
        ).scalars()
        out |= {str(sym).upper() for sym in held} | {str(sym).upper() for sym in sold}
    return out


def _add_security_ids(db, rows: Sequence[dict]) -> None:
    """The permanent stock id of each row, read as of the row's entry day, so a rename keeps one id, and the
    symbol that stock has TODAY (`current_symbol`, for linking a renamed stock to its current page). The row's
    own `symbol` stays the one saved at entry. Both None when the symbol is unknown (never guessed)."""
    from swing_trade_ml.services import identity
    from swing_trade_ml.services.identity.consumers import security_for_symbol

    today = datetime.now(IST).date()
    seen: dict[tuple[str, str], int | None] = {}
    current: dict[int, str | None] = {}
    for r in rows:
        key = (r["symbol"], r["entry_day"])
        if key not in seen:
            seen[key] = security_for_symbol(db, r["symbol"], on=date.fromisoformat(r["entry_day"]))
        sid = seen[key]
        r["security_id"] = sid
        if sid is not None and sid not in current:
            ref = identity.get_ref(db, sid, on_date=today)
            current[sid] = ref.symbol if ref is not None else None
        r["current_symbol"] = current.get(sid) if sid is not None else None


def _apply_ledger_scores(db, rows: Sequence[dict], sessions: Sequence[date]) -> None:
    """Scores come from the score ledger FIRST (source `brain`, by the permanent stock ID, so a rename keeps
    its days); the stored decision only fills a day the ledger has no row for. Post-release item 4.

    Sets on each row: `entry_score_source` and `latest_score_source` ("ledger" | "decision" | None),
    `latest_score_session` and `latest_score_model` (the newest reading in the report window), and
    `latest_score_age_sessions` (trading days between it and the report's last session, for an "old result"
    label). `entry_score`, `latest_score` and `score_band` take the ledger value when there is one. A missing
    score stays None, never 0; the decision's own word, WHY and outcome are untouched."""
    from swing_trade_ml.services.brain_score_trail import _ledger_points

    last_day = sessions[-1] if sessions else None
    limit = max(len(sessions), 1) + 5
    points: dict[int, dict[str, tuple]] = {}
    for r in rows:
        sid = r.get("security_id")
        if sid is not None and sid not in points:
            points[sid] = _ledger_points(db, sid, limit)
    for r in rows:
        line = points.get(r.get("security_id")) or {}
        entry = line.get(r["entry_day"])
        if entry is not None:
            r["entry_score"] = round(entry[1] * 100)
            r["score_band"] = band_of(entry[1] * 100)
        decided = r["entry_score"] is not None
        r["entry_score_source"] = "ledger" if entry is not None else ("decision" if decided else None)
        newest_day = max((d for d in line if d >= r["entry_day"]), default=None)
        if newest_day is not None:
            _, score, model = line[newest_day]
            r["latest_score"] = round(score * 100)
            r["latest_score_source"] = "ledger"
            r["latest_score_session"] = newest_day
            r["latest_score_model"] = model or None
            r["latest_score_age_sessions"] = (
                trading_days_between(date.fromisoformat(newest_day), last_day) if last_day else None
            )
        else:
            r["latest_score_source"] = "decision" if r["latest_score"] is not None else None
            r["latest_score_session"] = None
            r["latest_score_model"] = None
            r["latest_score_age_sessions"] = None


def build(
    db,
    start: date,
    end: date,
    book: str,
    *,
    words: Sequence[str] = (),
    bands: Sequence[str] = (),
    horizons: Sequence[int] = (),
    regimes: Sequence[str] = (),
    outcomes: Sequence[str] = (),
    current_only: bool = False,
    mine_only: bool = False,
    groww_users: Sequence[int] = (),
) -> dict:
    obs, sessions = load_observations(db, start, end, book)
    all_rows = build_rows(obs, sessions)
    rows = apply_filters(
        all_rows,
        words=words,
        bands=(),  # the band is judged after the ledger score is read (below)
        horizons=horizons,
        regimes=regimes,
        outcomes=outcomes,
        current_only=current_only,
        only_symbols=held_or_sold_symbols(db, book, groww_users) if mine_only else None,
    )
    _add_security_ids(db, rows)
    _apply_ledger_scores(db, rows, sessions)
    if bands:
        rows = [r for r in rows if r["score_band"] in bands]
    sealed_touched = any(r["sealed"] for r in all_rows)
    return {
        "from": start.isoformat(),
        "to": end.isoformat(),
        "sessions": len(sessions),
        "last_session": sessions[-1].isoformat() if sessions else None,
        "mine_only": mine_only,
        "rows": rows,
        "summary": summarise(rows),
        "seal": {
            "active": trial_seal.active() and sealed_touched,
            "from": (trial_seal.sealed_from().isoformat() if trial_seal.sealed_from() else None),
            "text": trial_seal.SEALED_TEXT,
            "outcome_filter_hides_sealed": bool(outcomes) and sealed_touched,
        },
        "options": {
            "words": [w for w in WORDS if any(r["word"] == w for r in all_rows)],
            "bands": [b for b, _, _ in SCORE_BANDS],
            "horizons": sorted({r["horizon_days"] for r in all_rows}),
            "regimes": sorted({r["regime"] for r in all_rows if r["regime"]}),
            "outcomes": list(OUTCOMES),
        },
    }
