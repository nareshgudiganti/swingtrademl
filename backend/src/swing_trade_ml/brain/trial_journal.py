# backend/src/swing_trade_ml/brain/trial_journal.py
"""Trial journal: over a run of sessions, what the app signalled and what following it would have done.

Read-only. For every session (a live nightly brain run) it records the banner and the brain's words,
then scores the ideas a follower could have taken with the settled rule used everywhere else
(`replay_scoring.strict_score`: next-day open, +8% / -4%, half out at +5%, 15 trading days, real costs):

- brain TRADE          what the app would actually have bought;
- brain top 5          the five highest-scored ideas of the day, whatever their word;
- score over 80        the top five among ideas scored 0.80 or more (owner's reading rule, 2026-10-09);
- version 1 buys       `ml_swing` BUY signals the same days.

Every set is set against "every stock" (a random pick has exactly that average). Ideas that have not had
15 sessions yet are listed as open and never counted. Fewer than `MIN_SESSIONS` sessions is reported as
"too early", not as a result. It changes no rule, no run and no stored decision.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from swing_trade_ml.brain.horizon_grid import summarise
from swing_trade_ml.brain.replay_scoring import HORIZON_BARS, STOP, TARGET, StrictOutcome

# The trial's fixed numbers live in trial_constants (#359) and are re-exported here unchanged.
from swing_trade_ml.brain.trial_constants import (  # noqa: F401
    GATE_IDEAS,
    GATE_MIN_IDEAS,
    MIN_SESSIONS,
    TRIAL_START,
)
from swing_trade_ml.brain.walk_forward import daily_edge, outcomes_for
from swing_trade_ml.services.recommendation_status import ELIGIBILITY_NOTE, classify_in_run
from swing_trade_ml.services.research_validity import plain_lines, research_summary

IST = ZoneInfo("Asia/Kolkata")
CLEARLY_WORSE = -0.01  # an average daily gap below every stock beyond this is called out first
SCORE_LINE = 0.80  # the owner reads scores of 80 and above
TOP_N = 5  # at most five ideas a day (owner decision 2026-10-09)
# tv22 (owner approved item B, 2026-10-25): from this session on, one paper slot is reserved for the brain
# and at most one brain idea a day counts (docs/superpowers/specs/2026-10-24-tv22-brain-reserved-slot.md).
# Sessions before and from it were judged under different room rules, so the journal also reports the two
# periods separately. The gate's numbers are unchanged. It is the first trading day after the deploy; if the
# deploy slips, move it to the first session after the deploy before any trial result is read.
TV22_CHANGE_DATE = date(2026, 10, 26)
SETS = ("brain_trade", "brain_blocked", "brain_top5", "brain_over_80", "v1_buys")
SET_NAMES = {
    "brain_trade": "Brain says TRADE",
    "brain_blocked": "TRADE blocked by the risk check (not counted)",
    "brain_top5": "Brain top 5 by score",
    "brain_over_80": "Score 80 or more (top 5)",
    "v1_buys": "Version 1 buys",
    "every_stock": "Every stock (random baseline)",
}


@dataclass(frozen=True, slots=True)
class Idea:
    symbol: str
    word: str  # the word that counts: the owner's overrule when there is one
    score: float | None
    # The brain said TRADE but the risk check (version 1's limits) lowered it to WATCH. Reported as
    # its own set so a stressed market still produces evidence; never counted toward the gate.
    blocked: bool = False
    # #697: False = a research experiment (read-time classification, services/recommendation_status.py).
    # Only a validated recommendation counts toward the gate. Defaults to True so a caller that does not
    # classify (tests, pure callers) behaves as before; `load_sessions` always classifies.
    eligible: bool = True


@dataclass(frozen=True, slots=True)
class Session:
    day: date
    banner: str | None
    ideas: tuple[Idea, ...]


def picks_for(session: Session, v1: Sequence[str] = ()) -> dict[str, list[str]]:
    """The symbols each followed set would have taken on one session."""
    scored = sorted(
        (i for i in session.ideas if i.score is not None), key=lambda i: (-i.score, i.symbol)
    )
    return {
        # Only validated recommendations count (#697); research-experiment TRADE words are counted apart.
        "brain_trade": sorted(i.symbol for i in session.ideas if i.word == "TRADE" and i.eligible),
        "brain_blocked": sorted(i.symbol for i in session.ideas if i.blocked),
        "brain_top5": [i.symbol for i in scored[:TOP_N]],
        "brain_over_80": [i.symbol for i in scored if i.score >= SCORE_LINE][:TOP_N],
        "v1_buys": sorted(set(v1)),
    }


def _open_so_far(bars: pd.DataFrame, day: date) -> float | None:
    """Move since the next day's open, for an idea that has not finished. Shown, never counted."""
    after = bars[bars["day"] > day]
    if after.empty:
        return None
    return float(after.iloc[-1]["close"]) / float(after.iloc[0]["open"]) - 1.0


def _outcome_row(sym: str, day: date, o: StrictOutcome | None, bars: dict[str, pd.DataFrame]) -> dict:
    if o is None:
        return {"symbol": sym, "status": "no data", "net": None, "days": None, "so_far": None}
    so_far = _open_so_far(bars[sym], day) if o.net_return is None and sym in bars else None
    return {"symbol": sym, "status": o.status, "net": o.net_return, "days": o.days, "so_far": so_far}


def index_baseline(index_bars: pd.DataFrame | None, days: Sequence[date], horizon: int) -> dict | None:
    """NIFTY bought at the open after each session and sold at the close of the `horizon`-th session:
    what simply holding the market would have done over the same days. No costs (an index fund's are
    small next to a stock trade's). A session without `horizon` later bars is open and not counted."""
    if index_bars is None or index_bars.empty:
        return None
    df = index_bars.sort_values("day").reset_index(drop=True)
    results, open_n = [], 0
    for d in days:
        after = df[df["day"] > d]
        if len(after) < horizon:
            open_n += 1
            continue
        results.append(float(after.iloc[horizon - 1]["close"]) / float(after.iloc[0]["open"]) - 1.0)
    return {
        "finished": len(results),
        "open": open_n,
        "avg": sum(results) / len(results) if results else None,
    }


def build_journal(
    sessions: Sequence[Session],
    bars: dict[str, pd.DataFrame],
    v1_by_day: dict[date, Sequence[str]] | None = None,
    *,
    index_bars: pd.DataFrame | None = None,
    horizon: int = HORIZON_BARS,
    target: float = TARGET,
    stop: float = STOP,
) -> dict:
    """Pure: sessions + price bars in, journal out. `index_bars` (NIFTY 50) adds the hold-the-market
    baseline; cash (0%) is always shown."""
    v1_by_day = v1_by_day or {}
    days = [s.day for s in sessions]
    outcomes = outcomes_for(bars, days, horizon, target, stop)
    # The baseline is the stocks the brain itself looked at that day, so a pick is always compared
    # with the same pool it was chosen from.
    looked_at = {s.day: {i.symbol for i in s.ideas} for s in sessions}
    everyone = {d: sorted(sym for sym in looked_at[d] if (sym, d) in outcomes) for d in days}

    picks_by_set: dict[str, dict[date, list[str]]] = {name: {} for name in SETS}
    for s in sessions:
        for name, syms in picks_for(s, v1_by_day.get(s.day, ())).items():
            picks_by_set[name][s.day] = syms

    def summaries_for(keep: set[date]) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for name in SETS:
            chosen = {d: syms for d, syms in picks_by_set[name].items() if d in keep}
            grouped: dict[date, list[StrictOutcome]] = {}
            open_n = 0
            for d, syms in chosen.items():
                outs = [outcomes[(sym, d)] for sym in syms if (sym, d) in outcomes]
                grouped[d] = outs
                open_n += sum(1 for o in outs if o.net_return is None)
            row = summarise(grouped)
            edge = daily_edge(chosen, {d: v for d, v in everyone.items() if d in keep}, outcomes)
            row.update(
                picked=sum(len(v) for v in chosen.values()),
                still_open=open_n,
                edge_vs_every_stock=sum(edge) / len(edge) if edge else None,
                edge_days=len(edge),
            )
            out[name] = row
        out["every_stock"] = summarise(
            {
                d: [outcomes[(sym, d)] for sym in syms if (sym, d) in outcomes]
                for d, syms in everyone.items()
                if d in keep
            }
        )
        return out

    summaries = summaries_for(set(days))
    summaries["nifty"] = index_baseline(index_bars, days, horizon)
    periods = []
    for label, keep in (
        ("before_tv22", [d for d in days if d < TV22_CHANGE_DATE]),
        ("from_tv22", [d for d in days if d >= TV22_CHANGE_DATE]),
    ):
        if keep:
            periods.append(
                {
                    "label": label,
                    "first_day": keep[0].isoformat(),
                    "last_day": keep[-1].isoformat(),
                    "sessions": len(keep),
                    "summaries": summaries_for(set(keep)),
                }
            )

    journal_days = []
    for s in sessions:
        words: dict[str, int] = {}
        for i in s.ideas:
            words[i.word] = words.get(i.word, 0) + 1
        journal_days.append(
            {
                "day": s.day.isoformat(),
                "banner": s.banner,
                "words": words,
                "picks": {
                    name: [_outcome_row(sym, s.day, outcomes.get((sym, s.day)), bars) for sym in picks_by_set[name][s.day]]
                    for name in SETS
                },
            }
        )

    n = len(sessions)
    return {
        "rule": {"horizon": horizon, "target": target, "stop": stop},
        "sessions": n,
        "first_day": days[0].isoformat() if days else None,
        "last_day": days[-1].isoformat() if days else None,
        "enough_sessions": n >= MIN_SESSIONS,
        "summaries": summaries,
        # #697: TRADE words that were research experiments: recorded and shown, never counted by the gate.
        "research_trade_ideas": sum(
            1 for s in sessions for i in s.ideas if i.word == "TRADE" and not i.eligible
        ),
        # Reported apart, never used by the gate (item B): the gate reads `summaries` above.
        "change_date": TV22_CHANGE_DATE.isoformat(),
        "periods": periods,
        "days": journal_days,
    }


def gate(journal: dict) -> dict:
    """The forward-gate answer (protocol section 5a) from a journal: 'too early', 'pass' or 'behind'.

    Only finished brain TRADE ideas count. Safety is not judged here: the journal has no account, so it
    cannot see a sector cap or drawdown halt being broken; the report says so.
    """
    row = journal["summaries"]["brain_trade"]
    finished, avg, edge = row["ideas"], row["avg_net"], row["edge_vs_every_stock"]
    out = {
        "sessions": journal["sessions"],
        "finished": finished,
        "profit": avg is not None and avg > 0,
        "beats_random": edge is not None and edge > 0,
        "clearly_worse": edge is not None and edge < CLEARLY_WORSE,
    }
    research = journal.get("research_trade_ideas", 0)
    if research and not finished:
        out["note"] = ELIGIBILITY_NOTE
    if journal["sessions"] < MIN_SESSIONS or finished < GATE_MIN_IDEAS:
        out["word"] = "too early"
    else:
        out["word"] = "pass" if out["profit"] and out["beats_random"] else "behind"
    return out


# --- reading the database -----------------------------------------------------------------------


def split_session_days(days, *, trading_days_only: bool = True):
    """(counted, excluded) from the IST days that have a finished nightly run (tracker tv27).

    A market holiday, a weekend, or a special session (for example Diwali Muhurat on a Sunday) is not a normal
    trading session: the brain re-decides on the previous close, so it adds no new data and must not count
    toward the minimum number of sessions. The decision is the owner's (tv27); with `trading_days_only=False`
    nothing is excluded, which is the behaviour before this change.
    """
    from swing_trade_ml.core.market_session import is_trading_day

    days = sorted(set(days))
    if not trading_days_only:
        return days, []
    return [d for d in days if is_trading_day(d)], [d for d in days if not is_trading_day(d)]


def load_sessions(
    db, start: date, end: date, *, live: bool = True, trading_days_only: bool = True
) -> list[Session]:
    """Nightly brain runs, one per IST day, with that day's ideas. `live=False` reads replayed runs
    instead (no TRADE words: the risk gate refuses a replay, so only the score-based sets fill in)."""
    from sqlalchemy import select

    from swing_trade_ml.core.config import settings
    from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
    from swing_trade_ml.strategies.brain import blocked_by_risk  # the same test the practice stage uses

    lo = datetime.combine(start, time(0, 0), tzinfo=IST)
    hi = datetime.combine(end + timedelta(days=1), time(0, 0), tzinfo=IST)
    runs = db.execute(
        select(BrainRun)
        .where(
            BrainRun.kind == "nightly",
            BrainRun.live.is_(live),
            BrainRun.status == "done",
            BrainRun.book == settings.TRADING_MODE,
            BrainRun.as_of >= lo,
            BrainRun.as_of < hi,
        )
        .order_by(BrainRun.started_at.asc())
    ).scalars()
    latest: dict[date, BrainRun] = {}
    for r in runs:  # a later run of the same day replaces an earlier one
        latest[r.as_of.astimezone(IST).date()] = r
    sessions = []
    counted, _excluded = split_session_days(latest, trading_days_only=trading_days_only)
    for day in counted:
        run = latest[day]
        rows = db.execute(
            select(BrainDecision).where(BrainDecision.run_id == run.id, BrainDecision.kind == "idea")
        ).scalars()
        ideas = tuple(
            # Only a model score or a calibrated chance ranks stocks; any other number is not a score.
            Idea(
                d.symbol,
                d.overruled_word or d.word,
                d.confidence if d.score_source else None,
                blocked=blocked_by_risk(d),
                eligible=classify_in_run(d, run).status == "recommendation",
            )
            for d in rows
        )
        sessions.append(Session(day, run.banner_mode, ideas))
    return sessions


# --- the report -----------------------------------------------------------------------------------


def _pct(x: float | None, digits: int = 2) -> str:
    return "n/a" if x is None else f"{x * 100:.{digits}f}%"


def plain_report(j: dict) -> str:
    r, s = j["rule"], j["summaries"]
    lines = ["# Trial journal", ""]
    research = j.get("research")
    if j["sessions"] == 0:
        if research and research["diagnostic_days"]:
            return "\n".join(["# Trial journal", "", *_diagnostic_lines(j)]) + "\n"
        return "# Trial journal\n\nNo live nightly brain runs in this range, so there is nothing to record.\n"
    if j.get("sealed"):
        return _sealed_report(j)
    if j.get("source") == "replay":
        lines += [
            "**Replay, not live.** These sessions were re-run on past days, so there are no TRADE words "
            "(the risk gate refuses replays) and the account is not simulated. Only the score-based sets mean anything.",
            "",
        ]
    lines += [
        f"{j['sessions']} sessions, {j['first_day']} to {j['last_day']}. Rule: next-day open, "
        f"+{r['target']:.0%} / -{r['stop']:.0%}, half out at +5%, {r['horizon']} trading days, costs and slippage included.",
        "",
    ]
    if research:
        lines += [*_diagnostic_lines(j), ""]
    g = gate(j)
    lines.append(f"**Gate answer: {g['word']}.** {_gate_text(g)}")
    if g["clearly_worse"]:
        lines.append("")
        lines.append("**Warning: brain TRADE ideas did more than 1 point worse per day than every stock.**")
    lines.append("")
    if j["enough_sessions"]:
        lines.append(f"{j['sessions']} sessions: the minimum of {MIN_SESSIONS} is met. Read the table below with its caveats.")
    else:
        lines.append(
            f"**Too early: {j['sessions']} of {MIN_SESSIONS} sessions.** The numbers below are a record, not a result."
        )
    lines += [
        "",
        "## What following each signal would have done (finished ideas only, after costs)",
        "| Followed | Picked | Finished | Still open | Hit target | Average per idea | Better than every stock |",
        "|---|---|---|---|---|---|---|",
    ]
    for name in (*SETS, "every_stock"):
        row = s[name]
        picked = row.get("picked", "")
        open_n = row.get("still_open", "")
        edge = _pct(row.get("edge_vs_every_stock")) if name != "every_stock" else "-"
        lines.append(
            f"| {SET_NAMES[name]} | {picked} | {row['ideas']} | {open_n} | {_pct(row['hit_rate'], 0)} | "
            f"{_pct(row['avg_net'])} | {edge} |"
        )
    nifty = s.get("nifty")
    if nifty is not None:
        lines.append(
            f"| NIFTY 50, held 15 sessions (no costs) | {nifty['finished'] + nifty['open']} | {nifty['finished']} | "
            f"{nifty['open']} | - | {_pct(nifty['avg'])} | - |"
        )
    lines.append("| Cash | - | - | - | - | 0.00% | - |")
    lines += _periods_lines(j, sealed=False)
    brain_finished = s["brain_trade"]["ideas"]
    lines += [
        "",
        "Read the bottom two rows as: would simply holding the market, or doing nothing, have done better?",
        "",
        f"Brain TRADE ideas finished: {brain_finished} of {GATE_IDEAS} the go-live gate asks for.",
        "",
        "## Session by session",
        "| Day | Banner | TRADE | WATCH | WAIT | AVOID | Top 5 and how each did |",
        "|---|---|---|---|---|---|---|",
    ]
    for d in j["days"]:
        w = d["words"]
        top = ", ".join(_pick_text(p) for p in d["picks"]["brain_top5"]) or "none"
        lines.append(
            f"| {d['day']} | {d['banner'] or '-'} | {w.get('TRADE', 0)} | {w.get('WATCH', 0)} | "
            f"{w.get('WAIT', 0)} | {w.get('AVOID', 0)} | {top} |"
        )
    lines += [
        "",
        "## Read this before drawing a conclusion",
        f"- An idea needs {r['horizon']} trading days to finish, so the last sessions of a window are still open. "
        f"A {MIN_SESSIONS}-session trial is only fully scored about {MIN_SESSIONS} sessions after it ends.",
        "- Ideas from the same day share one market; a few good or bad weeks can decide the result.",
        "- 'Better than every stock' is the average of daily differences. It has no confidence bound under 30 days.",
        "- The pool is the stocks the brain looked at each day (today's instrument list), so stocks that were "
        "later dropped are missing.",
        "- A daily candle cannot say whether the target or the stop came first; a bar touching both counts as the stop.",
        "- Nothing here changes a rule. Use it to see what the signals did, then decide.",
    ]
    return "\n".join(lines) + "\n"


def _diagnostic_lines(j: dict) -> list[str]:
    """A replay journal's validation block: what counted, and the diagnostic sessions shown apart (D2)."""
    lines = plain_lines(j["research"])
    d = j.get("diagnostic_only")
    if d and d["sessions"]:
        lines += ["", "## Diagnostic only sessions (not validated research, not in any number above)"]
        for day in d["days"]:
            words = ", ".join(f"{w} {n}" for w, n in sorted(day["words"].items())) or "no ideas"
            top = ", ".join(_pick_text(p) for p in day["picks"]["brain_top5"]) or "none"
            lines.append(f"- {day['day']}: {words}. Top 5 by score: {top}.")
    return lines


def _sealed_report(j: dict) -> str:
    """The journal of a range reaching the blind trial (services/trial_seal.seal_journal): counts only."""
    from swing_trade_ml.services import trial_seal

    r, s, g = j["rule"], j["summaries"], j.get("gate") or {}
    lines = [
        "# Trial journal",
        "",
        f"{j['sessions']} sessions, {j['first_day']} to {j['last_day']}. Rule: next-day open, "
        f"+{r['target']:.0%} / -{r['stop']:.0%}, half out at +5%, {r['horizon']} trading days, "
        "costs and slippage included.",
        "",
        trial_seal.journal_report_note(),
        "",
        f"**Gate: {g.get('word', 'too early')}.** {trial_seal.gate_counts_text(g)}",
        "",
        "## Counts (results sealed)",
        "| Followed | Picked | Finished | Still open |",
        "|---|---|---|---|",
    ]
    for name in SETS:
        row = s[name]
        lines.append(
            f"| {SET_NAMES[name]} | {row.get('picked', '')} | {row['ideas']} | {row.get('still_open', '')} |"
        )
    lines += _periods_lines(j, sealed=True)
    lines += [
        "",
        f"Brain TRADE ideas finished: {s['brain_trade']['ideas']} of {GATE_IDEAS} the go-live gate asks for.",
        "",
        "## Session by session",
        "| Day | Banner | TRADE | WATCH | WAIT | AVOID | Top 5 |",
        "|---|---|---|---|---|---|---|",
    ]
    for d in j["days"]:
        w = d["words"]
        top5 = d["picks"]["brain_top5"]
        top = ", ".join(p["symbol"] if d.get("sealed") else _pick_text(p) for p in top5) or "none"
        lines.append(
            f"| {d['day']} | {d['banner'] or '-'} | {w.get('TRADE', 0)} | {w.get('WATCH', 0)} | "
            f"{w.get('WAIT', 0)} | {w.get('AVOID', 0)} | {top} |"
        )
    lines += ["", "Nothing here changes a rule. Results are shown at the trial's evaluation."]
    return "\n".join(lines) + "\n"


PERIOD_NAMES = {"before_tv22": "Before the reserved slot", "from_tv22": "With the brain's reserved slot"}


def _periods_lines(j: dict, *, sealed: bool) -> list[str]:
    """Before / from the tv22 change, each period on its own (item B). Counts only when sealed."""
    periods = j.get("periods") or []
    if not periods:
        return []
    lines = [
        "",
        f"## Before and after the reserved slot (changed {j.get('change_date')})",
        "The two periods were judged under different room rules, so read them apart. The gate "
        "uses the whole range, unchanged.",
        "",
    ]
    if sealed:
        lines += [
            "| Period | Sessions | Followed | Picked | Finished | Still open |",
            "|---|---|---|---|---|---|",
        ]
    else:
        lines += [
            "| Period | Sessions | Followed | Picked | Finished | Still open | Hit target | Average |",
            "|---|---|---|---|---|---|---|---|",
        ]
    for p in periods:
        for name in SETS:
            row = p["summaries"][name]
            line = (
                f"| {PERIOD_NAMES.get(p['label'], p['label'])} ({p['first_day']} to {p['last_day']}) | "
                f"{p['sessions']} | {SET_NAMES[name]} | {row.get('picked', '')} | {row['ideas']} | "
                f"{row.get('still_open', '')} |"
            )
            if not sealed:
                line += f" {_pct(row.get('hit_rate'), 0)} | {_pct(row.get('avg_net'))} |"
            lines.append(line)
    return lines


def _gate_text(g: dict) -> str:
    if g["word"] == "too early":
        return (
            f"Needs {MIN_SESSIONS} sessions and {GATE_MIN_IDEAS} finished TRADE ideas; "
            f"has {g['sessions']} and {g['finished']}." + (f" {g['note']}" if g.get("note") else "")
        )
    parts = [
        "profit after costs: " + ("yes" if g["profit"] else "no"),
        "better than every stock: " + ("yes" if g["beats_random"] else "no"),
    ]
    tail = (
        " You may move to 'Your OK needed'; each buy still needs your Approve."
        if g["word"] == "pass"
        else " Stay in Practice and keep recording."
    )
    return "; ".join(parts) + "." + tail + " Safety limits are not checked by this report."


def _pick_text(p: dict) -> str:
    if p["status"] in ("target", "stop", "timeout"):
        return f"{p['symbol']} {p['status']} {_pct(p['net'], 1)}"
    if p["status"] == "open":
        return f"{p['symbol']} open ({_pct(p['so_far'], 1)} so far)"
    return f"{p['symbol']} {p['status']}"


def write_journal(j: dict, directory: Path) -> tuple[Path, Path]:
    directory.mkdir(parents=True, exist_ok=True)
    named = j if j["sessions"] else j["diagnostic_only"]  # a replay with no validated session
    stem = f"trial_journal_{named['first_day']}_{named['last_day']}"
    md, js = directory / f"{stem}.md", directory / f"{stem}.json"
    md.write_text(plain_report(j), encoding="utf-8")
    js.write_text(json.dumps(j, indent=1, default=str), encoding="utf-8")
    return md, js


def journal_for(db, start: date, end: date, *, replays: bool = False) -> dict:
    """Read sessions, prices, version 1's buys and NIFTY from the database and build the journal, with
    its gate answer. Read-only: shared by the command line and the API."""
    from swing_trade_ml.brain.replay_score import load_bars, v1_buys
    from swing_trade_ml.core.config import settings

    sessions = load_sessions(db, start, end, live=not replays)
    v1 = v1_buys(db, start, end)
    symbols = sorted({i.symbol for s in sessions for i in s.ideas} | {x for v in v1.values() for x in v})
    research, diagnostic = None, []
    if replays:  # D2: a replayed session counts only with same-session universe coverage
        research = research_summary(
            db, [s.day for s in sessions], stocks={s.day: [i.symbol for i in s.ideas] for s in sessions}
        )
        diagnostic = [s for s in sessions if s.day.isoformat() in research["diagnostic_days"]]
        sessions = [s for s in sessions if s.day.isoformat() in research["validated_days"]]
    upto = end + timedelta(days=60)  # ideas from the last session need about 15 more sessions to finish
    bars = load_bars(db, symbols, upto)
    index = settings.BENCHMARK_INDEX_SYMBOL
    index_bars = load_bars(db, [index], upto).get(index)
    journal = build_journal(sessions, bars, v1, index_bars=index_bars)
    journal["source"] = "replay" if replays else "live"
    journal["gate"] = gate(journal)
    if research is not None:
        journal["research"] = research
        journal["diagnostic_only"] = build_journal(diagnostic, bars, v1, index_bars=index_bars)
    return journal


def main(argv: Sequence[str] | None = None) -> int:
    from swing_trade_ml.db.session import SessionLocal

    p = argparse.ArgumentParser(description="Trial journal: signals, and what following them would have done")
    p.add_argument("--from", dest="start", required=True, help="YYYY-MM-DD: first session")
    p.add_argument("--to", dest="end", default=None, help="YYYY-MM-DD (default: today)")
    p.add_argument("--out", default="docs/brain/evidence")
    p.add_argument("--replays", action="store_true", help="read replayed runs (local practice) instead of live ones")
    p.add_argument(
        "--unsealed",
        action="store_true",
        help="show the blind trial's results; every use must be recorded in docs/brain/EXPOSURE-LEDGER.md",
    )
    a = p.parse_args(argv)
    start = date.fromisoformat(a.start)
    end = date.fromisoformat(a.end) if a.end else datetime.now(IST).date()
    with SessionLocal() as db:
        journal = journal_for(db, start, end, replays=a.replays)
    from swing_trade_ml.services import trial_seal

    if a.unsealed:
        print(trial_seal.unsealed_warning())
    elif not a.replays:
        journal = trial_seal.seal_journal(journal)  # the blind trial: counts only (live runs)
    print(plain_report(journal))
    if journal["sessions"] or journal.get("diagnostic_only", {}).get("sessions"):
        md, js = write_journal(journal, Path(a.out))
        print(f"Written: {md} and {js}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
