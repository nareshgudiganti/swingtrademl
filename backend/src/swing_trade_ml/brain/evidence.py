"""Per-decision evidence: which checks passed, blocked, had no answer or were switched off (#261, slice S1).

Pure functions over a finished BrainContext. Nothing here is stored yet: slice S3 writes the result with the
decision
(brain/service.py `_store`) and slice S2 adds the columns. Design:
docs/superpowers/specs/2026-12-04-261-brain-decision-evidence-design.md.

The builder reads the same facts the rules read; it never decides anything and never changes a word. States:
PASS (ran and allowed the idea), BLOCK (ran and held it back), UNAVAILABLE (should have answered and did not),
SKIPPED (switched off, in shadow, gated off, or not used for this kind of decision).

Limit until slice S4: which rule set the final word is read from the stored reason text
(`primary_reason_code`).
S4 records rule ids in the engine and replaces the text match.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import asdict
from typing import Any

from swing_trade_ml.brain import constitution
from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain.context import BrainContext
from swing_trade_ml.brain.contracts import IdeaWord, MarketMode
from swing_trade_ml.brain.modules.m01_quality.quality import QUALITY_FLOOR
from swing_trade_ml.brain.modules.m08_decide.policy import DecidePolicy
from swing_trade_ml.brain.modules.m08_decide.rules import AVOID_SITUATIONS
from swing_trade_ml.brain.modules.m11_sector.module import sector_index_of
from swing_trade_ml.brain.opinions import liked, pick_opinion
from swing_trade_ml.core.market_session import IST

EVIDENCE_VERSION = 1

PASS = "PASS"
BLOCK = "BLOCK"
UNAVAILABLE = "UNAVAILABLE"
SKIPPED = "SKIPPED"
STATES = (PASS, BLOCK, UNAVAILABLE, SKIPPED)

RECORD_KEYS = (
    "check",
    "required",
    "state",
    "module",
    "mode",
    "reason_code",
    "reason",
    "inputs_as_of",
    "value",
)

# Trace statuses (contracts.TraceEvent) mapped to the mode a check reports.
_MODE = {"used": "on", "shadow": "shadow", "fallback": "fallback", "skipped": "off", "rejected": "rejected"}

# Constitution reasons (brain/constitution.py) and their codes.
_CONSTITUTION_CODES = {
    constitution.NO_RISK_GATE: "NO_RISK_GATE",
    constitution.DATA_NOT_CHECKED: "DATA_NOT_CHECKED",
    constitution.NOT_APPROVED: "NOT_APPROVED",
    constitution.BAD_PLAN: "BAD_PLAN",
    constitution.MARKET_JUDGE_MISSING: "MARKET_NOT_JUDGED",
    constitution.DECISION_RULES_MISSING: "DECISION_RULES_NOT_RUN",
    constitution.MODEL_UNKNOWN: "MODEL_UNKNOWN",
}
# Constitution stop reasons that carry a detail after their opening words (constitution.py).
_CONSTITUTION_PREFIXES = (
    ("Owner paused new buys", "NEW_BUYS_PAUSED"),
    ("Market data is not reliable today", "MARKET_DATA_UNRELIABLE"),
    ("Data is not reliable today", "DATA_STALE"),
)

# Opening words of each M08 holding rule's reason (m08_decide/rules.py HOLDING_RULES); off_track is matched by
# the "What has changed:" sentence it always ends with.
_HOLDING_PREFIXES = (
    ("Stop hit", "stop_hit"),
    ("Up ", "first_target"),
    ("The market is careful and this stock is falling", "careful_market_falling"),
    ("Trailing NIFTY", "lagging_nifty"),
)
# Optional checks that a policy can switch off by rule id (DecidePolicy.disabled).
_RULE_OF_CHECK = {
    "sector": "sector_gate",
    "setups": "playbook_gate",
    "similar_cases": "negative_expected_result",
    "news_events": "event_window",
}

# Opening words of each M08 idea rule's reason (m08_decide/rules.py), mapped to the rule id. Pinned by a test
# against the rules' own text; replaced by recorded rule ids in slice S4.
_RULE_PREFIXES = (
    ("On the exchange's watch list", "exchange_watch_list"),
    ("The signals are weak or disagree", "weak_signals"),
    ("Good idea, but the risk check said no", "risk_check"),
    ("The risk check has not approved this trade", "NOT_APPROVED"),
    ("Similar cases lost money on average", "negative_expected_result"),
    ("Its sector", "sector_gate"),
    ("No classic setup", "playbook_gate"),
    ("The market is careful and this stock is falling", "defensive_needs_uptrend"),
)


def _record(
    check: str,
    *,
    required: bool,
    state: str,
    module: str,
    mode: str = "on",
    reason_code: str | None = None,
    reason: str = "",
    inputs_as_of: str | None = None,
    value: Any = None,
) -> dict:
    return {
        "check": check,
        "required": required,
        "state": state,
        "module": module,
        "mode": mode,
        "reason_code": reason_code,
        "reason": reason,
        "inputs_as_of": inputs_as_of,
        "value": value,
    }


def _modes(ctx: BrainContext) -> dict[str, str]:
    """Module id -> the mode it ran in this run, from the trace (last word wins)."""
    return {e.module_id: _MODE.get(e.status, e.status) for e in ctx.trace if e.module_id}


def _data_checks(ctx: BrainContext, symbol: str, mode: str) -> list[dict]:
    q = ctx.quality.get(symbol)
    if mode != "on":
        # M01 fell back, was off or in shadow: whatever quality record exists is not the data check's answer.
        return [
            _record(
                name,
                required=True,
                state=UNAVAILABLE,
                module="M01",
                mode=mode,
                reason_code="DATA_CHECK_NOT_RUN",
                reason="The data check did not answer in this run.",
                inputs_as_of=q.last_bar_date if q else None,
            )
            for name in ("data_quality", "data_freshness")
        ]
    if q is None:
        why = "No data check for this stock."
        return [
            _record(
                name,
                required=True,
                state=UNAVAILABLE,
                module="M01",
                mode=mode,
                reason_code="DATA_NOT_CHECKED",
                reason=why,
            )
            for name in ("data_quality", "data_freshness")
        ]
    good = q.score >= QUALITY_FLOOR
    quality = _record(
        "data_quality",
        required=True,
        state=PASS if good else BLOCK,
        module="M01",
        mode=mode,
        reason_code=None if good else "DATA_QUALITY",
        reason="; ".join(q.issues),
        inputs_as_of=q.last_bar_date,
        value=round(q.score, 4),
    )
    # One `fresh` flag carries both quality and freshness today (#275 L1): freshness is reported only once
    # quality passes, so a low-quality bar is not counted twice.
    if not good:
        fresh = _record(
            "data_freshness",
            required=True,
            state=SKIPPED,
            module="M01",
            mode=mode,
            reason_code="QUALITY_FAILED",
            reason="Not judged: the data check failed first.",
            inputs_as_of=q.last_bar_date,
        )
    else:
        fresh = _record(
            "data_freshness",
            required=True,
            state=PASS if q.fresh else BLOCK,
            module="M01",
            mode=mode,
            reason_code=None if q.fresh else "DATA_STALE",
            reason="" if q.fresh else f"The newest price is from {q.last_bar_date or 'an unknown day'}.",
            inputs_as_of=q.last_bar_date,
        )
    return [quality, fresh]


def _market_check(ctx: BrainContext, mode: str) -> dict:
    banner = ctx.banner
    judged = constitution.market_judge_answered(ctx)  # C2 holds new trades when it did not (A4)
    if judged and banner is not None and banner.mode == MarketMode.NO_NEW_TRADES:
        overall = ctx.quality.get("*")
        halted_by_rules = (
            not ctx.risk_gate_ran
            or (ctx.system is not None and ctx.system.entries_halted)
            or (overall is not None and not overall.fresh)
        )
        return _record(
            "market_state",
            required=True,
            state=BLOCK,
            module="constitution" if halted_by_rules else "M10",
            mode=mode,
            reason_code="NO_NEW_TRADES",
            reason=banner.headline,
            value=banner.mode.value,
        )
    if banner is None or mode != "on" or not judged:
        return _record(
            "market_state",
            required=True,
            state=UNAVAILABLE,
            module="M10",
            mode=mode,
            reason_code="MARKET_NOT_JUDGED",
            reason="The market judge did not answer.",
            value=banner.mode.value if banner else None,
        )
    return _record(
        "market_state",
        required=True,
        state=PASS,
        module="M10",
        mode=mode,
        reason=banner.headline,
        value=banner.mode.value,
    )


def _opinion_checks(
    ctx: BrainContext, symbol: str, score_model: dict | None, modes: dict[str, str]
) -> list[dict]:
    opinion = pick_opinion(o for o in ctx.opinions if o.symbol == symbol)
    module = "M06" if opinion is not None and opinion.source == "combined" else "fallback"
    mode = modes.get("M06", "off") if module == "M06" else "fallback"
    if opinion is None:
        return [
            _record(
                "model_opinion",
                required=True,
                state=UNAVAILABLE,
                module=module,
                mode=mode,
                reason_code="NO_SCORE",
                reason="No model score for this stock.",
            ),
            _record(
                "prediction_identity",
                required=True,
                state=SKIPPED,
                module="run",
                reason_code="NO_SCORE",
                reason="No score, so no model to name.",
            ),
        ]
    good = liked(opinion)  # the same test the rules and M07 use (opinions.liked)
    value = {
        "score": round(opinion.probability, 4) if opinion.probability is not None else None,
        "stance": round(opinion.stance, 4),
        "buy_level": opinion.threshold,
        # The score's own horizon: the combiner states it; for the active model it comes from the model record
        # (the fallback leaves it None when it does not know, fallbacks.py, M5 #697): unknown stays None, never a guess.
        "horizon_days": (
            opinion.horizon_days if opinion.source == "combined" else (score_model or {}).get("horizon_days")
        ),
        "source": opinion.source,
    }
    score = _record(
        "model_opinion",
        required=True,
        state=PASS if good else BLOCK,
        module=module,
        mode=mode,
        reason_code=None if good else "BELOW_BUY_LEVEL",
        value=value,
    )
    if opinion.source == "combined":
        identity_value = {"source": "combined", "evidence": opinion.evidence}
        known = bool(opinion.evidence)
    else:
        identity_value = dict(score_model) if score_model else None
        known = bool(score_model and score_model.get("version"))
    identity = _record(
        "prediction_identity",
        required=True,
        state=PASS if known else UNAVAILABLE,
        module="run",
        reason_code=None if known else "MODEL_UNKNOWN",
        value=identity_value,
    )
    return [score, identity]


def _risk_check(ctx: BrainContext, symbol: str, mode: str) -> dict:
    opinion = pick_opinion(o for o in ctx.opinions if o.symbol == symbol)
    if not ctx.risk_gate_ran:
        return _record(
            "risk_gate",
            required=True,
            state=UNAVAILABLE,
            module="M07",
            mode=mode,
            reason_code="NO_RISK_GATE",
            reason=constitution.NO_RISK_GATE,
        )
    v = ctx.verdicts.get(symbol)
    if v is None and opinion is not None and liked(opinion):
        # A liked idea must have a verdict; the rule holds it at WATCH without one (rules._risk_check).
        return _record(
            "risk_gate",
            required=True,
            state=UNAVAILABLE,
            module="M07",
            mode=mode,
            reason_code="NOT_APPROVED",
            reason="The risk check has not approved this trade.",
        )
    if v is None:
        return _record(
            "risk_gate",
            required=True,
            state=SKIPPED,
            module="M07",
            mode=mode,
            reason_code="NOT_A_CANDIDATE",
            reason="Not sent to the risk gate (not a liked idea).",
        )
    if v.allowed:
        return _record(
            "risk_gate", required=True, state=PASS, module="M07", mode=mode, value={"max_qty": v.max_qty}
        )
    return _record(
        "risk_gate",
        required=True,
        state=BLOCK,
        module="M07",
        mode=mode,
        reason_code=v.rule or "REFUSED",
        reason=v.reason,
    )


def _rule_effect(decision: c.Decision, prefix: str) -> str | None:
    """BLOCK when the rule's reason is on record; PASS when the final word is above WAIT (a WAIT rule
    that fired would have lowered it); None when a more cautious word could hide it (recorded in S4)."""
    if any(r.startswith(prefix) for r in decision.reasons):
        return BLOCK
    if c.rank(decision.word) > c.rank(IdeaWord.WAIT):
        return PASS
    return None


def _optional_checks(
    ctx: BrainContext,
    decision: c.Decision,
    symbol: str,
    modes: dict[str, str],
    policy: DecidePolicy,
    sector_gate_top_n: int,
    playbook_gate: bool,
) -> list[dict]:
    out = []
    # Sector (M11): required only while the sector gate is on.
    if sector_gate_top_n <= 0:
        out.append(
            _record(
                "sector",
                required=False,
                state=SKIPPED,
                module="M11",
                mode=modes.get("M11", "off"),
                reason_code="GATE_OFF",
                reason="The strongest-sectors gate is off.",
            )
        )
    else:
        # The same lookup M08 uses (m08_decide/module.py): the stock's sector index, then that sector's rank.
        idx = sector_index_of(symbol)
        state_by_name = {s.sector: s for s in ctx.sectors.values()}
        sector = state_by_name.get(idx) if idx is not None else None
        if sector is None:
            state, code = UNAVAILABLE, "NO_SECTOR_RANK"
        elif sector.rank > sector_gate_top_n:
            state, code = BLOCK, "sector_gate"
        else:
            state, code = PASS, None
        out.append(
            _record(
                "sector",
                required=True,
                state=state,
                module="M11",
                mode=modes.get("M11", "off"),
                reason_code=code,
                value={"top_n": sector_gate_top_n, "rank": sector.rank if sector else None},
            )
        )
    # Setups (M12): required only while the playbook gate is on.
    if not playbook_gate:
        setups_state, setups_code = SKIPPED, "GATE_OFF"
    else:
        effect = _rule_effect(decision, "No classic setup")
        setups_state = effect or SKIPPED
        setups_code = {BLOCK: "playbook_gate", PASS: None}.get(effect, "NOT_RECORDED_UNTIL_S4")
    out.append(
        _record(
            "setups",
            required=playbook_gate,
            state=setups_state,
            module="M12",
            mode=modes.get("M12", "off"),
            reason_code=setups_code,
        )
    )
    # Similar cases (M05): optional; under the minimum, the count is kept instead of hidden (#276).
    m05 = modes.get("M05", "off")
    recall = ctx.recalls.get(symbol)
    if m05 != "on":
        out.append(
            _record(
                "similar_cases",
                required=False,
                state=SKIPPED,
                module="M05",
                mode=m05,
                reason_code="MODULE_NOT_ON",
                reason="Similar-case memory is not switched on.",
            )
        )
    elif recall is None:
        out.append(
            _record(
                "similar_cases",
                required=False,
                state=UNAVAILABLE,
                module="M05",
                mode=m05,
                reason_code="NO_SIMILAR_CASES",
                value=0,
            )
        )
    elif recall.n_similar < policy.min_similar_cases:
        out.append(
            _record(
                "similar_cases",
                required=False,
                state=UNAVAILABLE,
                module="M05",
                mode=m05,
                reason_code="TOO_FEW_SIMILAR_CASES",
                value=recall.n_similar,
                reason=f"{recall.n_similar} similar cases found; {policy.min_similar_cases} needed.",
            )
        )
    else:
        effect = _rule_effect(decision, "Similar cases lost money")
        out.append(
            _record(
                "similar_cases",
                required=False,
                state=effect or SKIPPED,
                module="M05",
                mode=m05,
                reason_code={BLOCK: "negative_expected_result", PASS: None}.get(
                    effect, "NOT_RECORDED_UNTIL_S4"
                ),
                value=recall.n_similar,
            )
        )
    # News and events (M13): a results window is an AVOID (rules._event_window).
    m13 = modes.get("M13", "off")
    events = [s for s in ctx.situations if s.subject == symbol and s.label in AVOID_SITUATIONS]
    if events:
        out.append(
            _record(
                "news_events",
                required=False,
                state=BLOCK,
                module="M13",
                mode=m13,
                reason_code="EVENT_WINDOW",
                reason=(events[0].evidence or (events[0].label,))[0],
            )
        )
    elif m13 != "on":
        out.append(
            _record(
                "news_events",
                required=False,
                state=SKIPPED,
                module="M13",
                mode=m13,
                reason_code="MODULE_NOT_ON",
            )
        )
    else:
        out.append(_record("news_events", required=False, state=PASS, module="M13", mode=m13))
    return out


def primary_reason_code(
    decision: c.Decision,
    verdict: c.RiskVerdict | None,
    situations: Iterable[c.Situation] = (),
    banner: c.Banner | None = None,
) -> str | None:
    """The code of what set the final word: None for a TRADE / HOLD, "UNMAPPED" for a reason this version
    cannot name (never a guess)."""
    first = decision.downgrade_reason or (decision.reasons[0] if decision.reasons else "")
    if decision.word in (IdeaWord.TRADE, c.HoldingWord.HOLD) or not first:
        return None
    if decision.kind == "holding":
        if "What has changed:" in first:
            return "off_track"
        for prefix, rule in _HOLDING_PREFIXES:
            if first.startswith(prefix):
                return rule
        return "UNMAPPED"
    if first in _CONSTITUTION_CODES:
        return _CONSTITUTION_CODES[first]
    for prefix, code in _CONSTITUTION_PREFIXES:
        if first.startswith(prefix):
            return code
    # A TRADE the constitution capped with the market judge's own halt headline (constitution.py:64-68).
    if (
        banner is not None
        and banner.mode == MarketMode.NO_NEW_TRADES
        and first in (banner.headline, *banner.reasons)
    ):
        return "NO_NEW_TRADES"
    for prefix, rule in _RULE_PREFIXES:
        if first.startswith(prefix):
            if rule == "risk_check" and verdict is not None and not verdict.allowed and verdict.rule:
                return verdict.rule
            return rule
    events = [s for s in situations if s.subject == decision.symbol and s.label in AVOID_SITUATIONS]
    if decision.word == IdeaWord.AVOID and events:
        return "event_window"  # rules._event_window: its text is the event's own sentence
    return "UNMAPPED"


def decision_checks(
    ctx: BrainContext,
    decision: c.Decision,
    *,
    score_model: dict | None,
    policy: DecidePolicy,
    sector_gate_top_n: int,
    playbook_gate: bool,
) -> list[dict]:
    """Every check behind one stored decision, in path order. Pure: same context in, same list out."""
    modes = _modes(ctx)
    symbol = decision.symbol
    records = _data_checks(ctx, symbol, modes.get("M01", "off"))
    records.append(_market_check(ctx, modes.get("M10", "off")))
    if decision.kind == "holding":
        # Holding rules (m08_decide/rules.py HOLDING_RULES) use neither the score nor the risk gate.
        for name, module in (
            ("model_opinion", "fallback"),
            ("prediction_identity", "run"),
            ("risk_gate", "M07"),
        ):
            records.append(
                _record(
                    name, required=False, state=SKIPPED, module=module, reason_code="NOT_USED_FOR_HOLDINGS"
                )
            )
    else:
        records.extend(_opinion_checks(ctx, symbol, score_model, modes))
        records.append(_risk_check(ctx, symbol, modes.get("M07", "off")))
    # An idea below TRADE was held back; a holding word (EXIT, REDUCE, MONITOR) is the answer, not a block.
    held_back = decision.kind != "holding" and decision.word is not IdeaWord.TRADE
    rules_ran = constitution.decision_rules_answered(ctx)
    if decision.kind != "holding" and not rules_ran:
        # The decide fallback answered: the M08 rules never looked at this idea (A4, constitution C13).
        records.append(
            _record(
                "decision_rules",
                required=True,
                state=UNAVAILABLE,
                module="M08",
                mode=modes.get("M08", "fallback"),
                reason_code="DECISION_RULES_NOT_RUN",
                reason=constitution.DECISION_RULES_MISSING,
                value=decision.word.value,
            )
        )
    else:
        records.append(_decision_rules_record(ctx, decision, symbol, modes, held_back))
    if decision.kind != "holding":
        records.extend(
            _optional_checks(ctx, decision, symbol, modes, policy, sector_gate_top_n, playbook_gate)
        )
    return [_finish(r, ctx, symbol, policy) for r in records]


def _decision_rules_record(
    ctx: BrainContext, decision: c.Decision, symbol: str, modes: dict[str, str], held_back: bool
) -> dict:
    return _record(
        "decision_rules",
        required=True,
        state=BLOCK if held_back else PASS,
        module="M08",
        mode=modes.get("M08", "on"),
        reason_code=primary_reason_code(decision, ctx.verdicts.get(symbol), ctx.situations, ctx.banner),
        reason=decision.reasons[0] if decision.reasons else "",
        value=decision.word.value,
    )


def _finish(record: dict, ctx: BrainContext, symbol: str, policy: DecidePolicy) -> dict:
    """Two rules applied to every record: a rule the policy switched off is SKIPPED, and every required check
    that ran names the date of the inputs it judged (the stock's newest bar, else the run's own day)."""
    rule = _RULE_OF_CHECK.get(record["check"])
    if rule is not None and rule in policy.disabled:
        record = {
            **record,
            "state": SKIPPED,
            "reason_code": "RULE_DISABLED",
            "reason": f"Rule {rule} is off.",
        }
    if record["required"] and record["state"] != SKIPPED and not record["inputs_as_of"]:
        run_day = ctx.request.as_of.astimezone(IST).date().isoformat()
        snap = ctx.snapshots.get(symbol)
        quality = ctx.quality.get(symbol)
        stock_day = (snap.as_of if snap else None) or (quality.last_bar_date if quality else None) or run_day
        per_stock = record["check"] in ("model_opinion", "prediction_identity")
        record = {**record, "inputs_as_of": stock_day if per_stock else run_day}
    return record


def check_counts(per_decision: Iterable[list[dict]]) -> dict[str, dict[str, int]]:
    """{check: {state: n}} over a run's decisions, for the admin screens."""
    counts: dict[str, dict[str, int]] = {}
    for records in per_decision:
        for r in records:
            bucket = counts.setdefault(r["check"], dict.fromkeys(STATES, 0))
            bucket[r["state"]] += 1
    return counts


def policy_record(policy: DecidePolicy, *, sector_gate_top_n: int, playbook_gate: bool) -> dict:
    """The decision numbers a run used, with a short version hash, so a stored run names its policy."""
    values = asdict(policy)
    values["disabled"] = sorted(values.get("disabled") or ())
    values["sector_gate_top_n"] = int(sector_gate_top_n)
    values["playbook_gate"] = bool(playbook_gate)
    canonical = json.dumps(values, sort_keys=True, separators=(",", ":"))
    return {"version": hashlib.sha256(canonical.encode()).hexdigest()[:16], "values": values}
