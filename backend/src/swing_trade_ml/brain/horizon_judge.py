"""#697 L1: judge each stock on each horizon with the one shared decision engine (M08).

For every horizon: its own opinion, its own policy from the rules table (policy.py), a compatibility check,
and an explicit state when it cannot decide. Scores are never averaged or borrowed across horizons. The
results are records beside the experiment's decisions; nothing buys or sizes from them. Pure.

NOT FOR EVALUATING A HORIZON: each record inherits the experiment's risk-gate answer. M07 judged the
opinion the experiment picked (not this horizon's) and sized on the experiment's -4% stop, so a record's
word can reflect another score's verdict. Per-horizon risk answers need an M07 change that is not made.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace

from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain.horizon_memory import PROFILE_PREFIX, HorizonRecall
from swing_trade_ml.brain.horizon_scores import OWN_SCORE
from swing_trade_ml.brain.horizons.policy import DEFAULT_POLICIES, HORIZONS, HorizonPolicy, policy_refusal
from swing_trade_ml.brain.modules.m08_decide.engine import IdeaFacts, decide_idea
from swing_trade_ml.brain.modules.m08_decide.policy import DEFAULT_POLICY, DecidePolicy
from swing_trade_ml.brain.opinions import is_modifier, pick_opinion
from swing_trade_ml.brain.score_wording import pts
from swing_trade_ml.core import research_config
from swing_trade_ml.services.recommendation_status import find_validated

# Every horizon policy has a stop, so only a model trained on "target before stop" answers its question.
REQUIRED_LABEL_KIND = "barrier"
NO_MEMORY = "No similar-case record exists for this horizon yet."


def decide_policy(rule: HorizonPolicy, base: DecidePolicy = DEFAULT_POLICY) -> DecidePolicy:
    """The engine's numbers for one horizon: the rule table's trade rule, the other thresholds unchanged."""
    return replace(
        base,
        target_pct=rule.target_pct,
        stop_pct=rule.stop_pct,
        first_target_pct=rule.half_out_pct or rule.target_pct,
        horizon_days=rule.max_sessions,
    )


def assess(
    symbol: str, horizon: int, opinions: Iterable[c.Opinion], rule: HorizonPolicy | None
) -> tuple[c.HorizonDecision, c.Opinion | None]:
    """The horizon's state before any decision, and the opinion that may decide it (None unless "decided")."""

    def record(state: str, reason: str, o: c.Opinion | None = None) -> c.HorizonDecision:
        identity = {}
        if o is not None:
            identity = {
                "source": o.source,
                "score": o.probability,
                "model_id": o.model_id,
                "model_name": o.model_name,
                "model_version": o.model_version,
                "label_kind": o.label_kind,
                "prediction_horizon_days": o.horizon_days,
                "model_target_pct": o.target_pct,
                "model_stop_pct": o.stop_pct,
            }
        if rule is not None:
            identity.update(
                policy_code=rule.code,
                target_pct=rule.target_pct,
                stop_pct=rule.stop_pct,
                half_out_pct=rule.half_out_pct,
            )
        # A "decided" record gets its Decision from the caller before it leaves this module.
        return c.HorizonDecision(symbol=symbol, horizon=horizon, state=state, reason=reason, **identity)

    if rule is None or not rule.approved or rule.horizon != horizon:
        return record("no_policy", f"No approved policy for {horizon} sessions."), None
    scored = [o for o in opinions if not is_modifier(o)]
    # #697 L2: where the horizon reader answered, its answer alone counts (score or none).
    exact = next((o for o in scored if o.horizon_days == horizon and o.evidence == OWN_SCORE), None)
    if exact is None:
        own = pick_opinion(o for o in scored if o.horizon_days == horizon)
    else:
        own = None if exact.probability is None else replace(exact, evidence="")
    if own is None or own.probability is None or own.threshold is None:
        why = f"No {horizon}-session score for this stock."
        if any(o.horizon_days is None for o in scored):
            why += " A score without a recorded horizon is not used."
        if exact is not None and exact.probability is None and exact.reasons:
            why = exact.reasons[0]  # the horizon reader says why (for example a stale price)
        return record("missing", why, own), None
    if not own.model_name or not own.model_version:
        return record("incompatible", "The model behind this score is not recorded.", own), None
    label = f"{own.model_name} {own.model_version}"
    if own.label_kind != REQUIRED_LABEL_KIND:
        kind = own.label_kind or "not recorded"
        why = f"{label} was trained on a different kind of question ({kind}) from a target-and-stop rule."
        return record("incompatible", why, own), None
    refusal = policy_refusal(label, own.target_pct, own.stop_pct, rule, True)
    if refusal:
        return record("incompatible", f"{refusal}.", own), None
    if research_config.is_research_only(horizon):
        return record("research_only", f"The {horizon}-session horizon is research only.", own), None
    entry = own.source == "model" and find_validated(
        research_config.validated_models(),
        model_name=own.model_name,
        model_version=own.model_version,
        model_id=own.model_id,
        label_kind=own.label_kind,
        horizon=horizon,
        target_pct=rule.target_pct,
        stop_pct=rule.stop_pct,
        policy_code=rule.code,
    )
    if not entry:
        return record("unvalidated", f"{label} has not been validated for {rule.code}.", own), None
    return record("decided", f"{label} is validated for {rule.code}.", own), own


def _score_record(
    record: c.HorizonDecision, rule: HorizonPolicy, score_model: dict | None, own_score: bool = False
) -> dict | None:
    """What this score really meant on unseen days, from this horizon's own evidence only."""
    if record.score is None:
        return None
    from swing_trade_ml.brain import score_evidence  # late: it imports the installed modules

    identity = {
        "model_id": record.model_id,
        "name": record.model_name,
        "version": record.model_version,
        "label_kind": record.label_kind,
        "horizon_days": record.prediction_horizon_days,
        "target_return": record.model_target_pct,
        "stop_return": record.model_stop_pct,
    }
    # The run's own record of its model also carries the file and input fingerprints.
    if score_model and all(score_model.get(k) == identity[k] for k in score_evidence.IDENTITY_KEYS):
        identity = score_model
    elif own_score:
        # A horizon reader's model (L2): the reader recorded the hash of the file it scored with. Read only
        # for a score the reader gave in this run, never for a replayed or borrowed one.
        from swing_trade_ml.brain import horizon_scores

        known = horizon_scores.scored_by(record.model_id, record.model_name, record.model_version)
        if known and all(known.get(k) == identity[k] for k in score_evidence.IDENTITY_KEYS):
            identity = known
    bar = None
    if own_score:
        from swing_trade_ml.brain import horizon_scores

        day = horizon_scores.scored_bar(record.symbol, rule.horizon)
        bar = day.isoformat() if day else None
    scored_by = {  # every scored record names the file that scored it, evidence or not
        "model_id": identity.get("model_id"),
        "name": identity.get("name"),
        "version": identity.get("version"),
        "artifact_sha256": identity.get("artifact_sha256") or "not recorded",
        "inputs_fingerprint": identity.get("inputs_fingerprint") or "not recorded",
        "scored_bar": bar,  # the daily bar the score was computed from (None: not recorded)
    }
    choice = score_evidence.evidence_for_rule(identity, rule.horizon, rule.target_pct, rule.stop_pct)
    # #697 T4: the strict per-horizon record (missing / insufficient / unvalidated / available + trace).
    strict = score_evidence.horizon_evidence(rule.horizon, identity)
    strict = {k: v for k, v in strict.items() if k != "evidence"}  # the file's body is not stored per row
    # A quoted track record only where the strict record says "available"; otherwise just the status.
    if choice.evidence is None or strict["status"] != "available":
        return {
            "status": strict["status"] if choice.evidence is not None else choice.status,
            "horizon_evidence": strict,
            "scored_by": scored_by,
        }
    return {
        **score_evidence.present(record.score, choice.evidence),
        "status": choice.status,
        "horizon_evidence": strict,
        "scored_by": scored_by,
    }


def _judge(
    facts: IdeaFacts,
    rule: HorizonPolicy,
    opinion: c.Opinion,
    base: DecidePolicy,
    memory: HorizonRecall | None,
    profile: str | None,
) -> c.Decision:
    policy = decide_policy(rule, base)
    # M05's similar cases answer one question only; they are evidence for the horizon that asks it.
    same_question = (rule.horizon, rule.target_pct, rule.stop_pct) == (
        base.horizon_days,
        base.target_pct,
        base.stop_pct,
    )
    # The experiment's risk answer (see the module docstring); its note is about the experiment's order.
    verdict = None if facts.verdict is None else replace(facts.verdict, note="")
    if memory is not None:
        recall = memory.recall if memory.used else None
    else:
        recall = facts.recall if same_question else None
    # M12's profile line is about the experiment's rule: another horizon shows only its own.
    notes = facts.notes
    if profile or not same_question:
        notes = tuple(n for n in notes if not n.startswith(PROFILE_PREFIX))
        notes += (profile,) if profile else ()
    d = decide_idea(replace(facts, opinion=opinion, verdict=verdict, recall=recall, notes=notes), policy)
    # The policy's score floor holds whatever the engine said; downgrade() only ever lowers.
    if opinion.probability < rule.trade_min_score:
        lower = c.IdeaWord.WATCH if opinion.probability >= rule.watch_min_score else c.IdeaWord.WAIT
        needs = rule.trade_min_score if lower is c.IdeaWord.WATCH else rule.watch_min_score
        why = f"Score {pts(opinion.probability)} is below the {pts(needs)} {rule.code} needs."
        d = c.downgrade(d, lower, why)
    evidence = d.evidence_text
    if not same_question and memory is None:
        evidence = evidence.replace("Similar-case check is not switched on yet.", NO_MEMORY)
    # No quantity: the risk gate sized on the experiment's stop, not this horizon's (M07 is unchanged).
    return replace(d, qty=0, horizon_days=rule.horizon, evidence_text=evidence)


def judge_horizons(
    idea_facts: Mapping[str, IdeaFacts],
    opinions: Iterable[c.Opinion],
    base: DecidePolicy = DEFAULT_POLICY,
    policies: Mapping[int, HorizonPolicy] = DEFAULT_POLICIES,
    memory: Mapping[tuple[str, int], HorizonRecall] | None = None,
    profiles: Mapping[tuple[str, int], str] | None = None,
    score_model: dict | None = None,
) -> tuple[c.HorizonDecision, ...]:
    """One record per stock and horizon."""
    by_symbol: dict[str, list[c.Opinion]] = {}
    for o in opinions:
        by_symbol.setdefault(o.symbol, []).append(o)
    out = []
    for symbol, facts in idea_facts.items():
        for horizon in HORIZONS:
            rule = policies.get(horizon)
            record, opinion = assess(symbol, horizon, by_symbol.get(symbol, []), rule)
            own = (memory or {}).get((symbol, horizon))
            own_score = any(
                o.horizon_days == horizon and o.evidence == OWN_SCORE and o.probability is not None
                for o in by_symbol.get(symbol, [])
            )
            if rule is not None:
                # Cases graded under another rule than this policy's are never lent to it.
                if own is not None and (own.target_pct, own.stop_pct) != (rule.target_pct, rule.stop_pct):
                    own = None
                record = replace(
                    record,
                    memory=own.record() if own else None,
                    score_evidence=_score_record(record, rule, score_model, own_score),
                )
            if opinion is not None:
                line = (profiles or {}).get((symbol, horizon))
                record = replace(record, decision=_judge(facts, rule, opinion, base, own, line))
            out.append(record)
    return tuple(out)
