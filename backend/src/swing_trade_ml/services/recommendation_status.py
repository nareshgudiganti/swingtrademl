# ruff: noqa: E501 (long explanatory lines)
"""Is a stored Brain idea a recommendation, or a research experiment? (#697)

One function, `classify`, decides it at READ time from fields the decision row already holds plus the run's
recorded model and policy. Nothing is written, nothing stored is changed, and the Brain's decision engine is not
touched: the 5-day-score / 15-day-plan experiment keeps running and recording exactly as before.

An idea is a recommendation only if ALL hold:
  1. the score's horizon equals the plan's horizon;
  2. the scoring model (name and version, plus id where present) equals an entry of the validated-model list
     (core/research_config.py, owner-approved, empty today);
  3. the entry's horizon, label kind, target and stop equal the plan's policy (and the model's own trained rule);
  4. the entry's policy code equals the plan's policy code;
  5. the score is the model's own (`score_source == "model"`), not a combined or unrecorded one.

Anything unknown means research experiment: this only ever moves toward caution. `actionable` is true only for a
recommendation whose (effective) word is TRADE. Holdings are `not_applicable` (they use HOLD/MONITOR/REDUCE/EXIT).

Reuses brain/horizons: `horizon_refusal` (guard), `policy_refusal` and `policy_for_rule` (policy).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from swing_trade_ml.brain.horizons.guard import horizon_refusal
from swing_trade_ml.brain.horizons.policy import DEFAULT_POLICIES, policy_for_rule, policy_refusal, same_rule
from swing_trade_ml.core import research_config
from swing_trade_ml.core.research_config import ValidatedModel

RECOMMENDATION = "recommendation"
RESEARCH_EXPERIMENT = "research_experiment"
NOT_APPLICABLE = "not_applicable"

HORIZON_MISMATCH = "HORIZON_MISMATCH"
MODEL_NOT_VALIDATED = "MODEL_NOT_VALIDATED"
POLICY_MISMATCH = "POLICY_MISMATCH"
SCORE_NOT_FROM_MODEL = "SCORE_NOT_FROM_MODEL"
MODEL_UNKNOWN = "MODEL_UNKNOWN"
HORIZON_UNKNOWN = "HORIZON_UNKNOWN"

# The plain-English reason an eligibility count is zero while ideas exist (M18 gate and trial journal, #697).
ELIGIBILITY_NOTE = "0 eligible: no validated model for this plan"

# Shown wherever an idea is not actionable: plain English, no jargon.
RESEARCH_SHORT = "Research experiment, not a recommendation"


@dataclass(frozen=True, slots=True)
class Reason:
    code: str
    text: str

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "text": self.text}


@dataclass(frozen=True, slots=True)
class RecommendationStatus:
    status: str
    actionable: bool
    reasons: tuple[Reason, ...] = ()
    experiment: str | None = None
    validated_model: dict | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "actionable": self.actionable,
            "reasons": [r.as_dict() for r in self.reasons],
            "experiment": self.experiment,
            "validated_model": self.validated_model,
        }


def _get(obj: Any, name: str) -> Any:
    return obj.get(name) if isinstance(obj, Mapping) else getattr(obj, name, None)


def effective_word(decision: Any) -> str | None:
    """The word actually in force: the owner's overrule (always more careful) wins over the Brain's own word."""
    return _get(decision, "overruled_word") or _get(decision, "word")


def _values(run_policy: Mapping | None) -> Mapping | None:
    """The plan numbers of a run: accepts the manifest's policy record ({"version", "values"}) or the values."""
    if not isinstance(run_policy, Mapping):
        return None
    inner = run_policy.get("values")
    return inner if isinstance(inner, Mapping) else run_policy


def _identity(
    decision: Any, model_record: Mapping | None
) -> tuple[str | None, str | None, int | None] | None:
    """(name, version, id) of the scoring model from the decision row, else the run's record; None when unknown
    or when the two disagree (an unconfirmed model never counts as validated)."""
    rec = model_record or {}
    rec_part = (rec.get("name"), rec.get("version"), rec.get("model_id"))
    row_part = (_get(decision, "model_name"), _get(decision, "model_version"), _get(decision, "model_id"))
    name = row_part[0] or rec_part[0]
    version = row_part[1] or rec_part[1]
    if not name or not version:
        return None
    for mine, theirs in zip(row_part, rec_part, strict=True):
        if mine is not None and theirs is not None and mine != theirs:
            return None
    return name, version, row_part[2] if row_part[2] is not None else rec_part[2]


def _entry_matches(
    e: ValidatedModel,
    identity: tuple[str | None, str | None, int | None],
    model_record: Mapping | None,
    pred: int | None,
    plan_horizon: int | None,
    plan_target: float | None,
    plan_stop: float | None,
    plan_code: str | None,
) -> bool:
    """Every part of the match rule against one entry (identity is checked by the caller)."""
    rec = model_record or {}
    label_ok = rec.get("label_kind") is not None and rec.get("label_kind") == e.label_kind
    return bool(
        label_ok
        and pred is not None
        and e.horizon_days == pred == plan_horizon
        and same_rule(e.target_pct, plan_target)
        and same_rule(e.stop_pct, plan_stop)
        and plan_code is not None
        and e.policy_code == plan_code
        and same_rule(rec.get("target_return"), e.target_pct)
        and same_rule(rec.get("stop_return"), e.stop_pct)
    )


def find_validated(
    entries: Iterable[ValidatedModel],
    *,
    model_name: str,
    model_version: str,
    model_id: int | None,
    label_kind: str,
    horizon: int,
    target_pct: float,
    stop_pct: float,
    policy_code: str,
) -> ValidatedModel | None:
    """The validated entry for exactly this model under exactly this rule, else None. The same match rule as
    `classify`, for a caller that holds a live opinion rather than a stored decision (#697 L1)."""
    record = {"label_kind": label_kind, "target_return": target_pct, "stop_return": stop_pct}
    identity = (model_name, model_version, model_id)
    for e in entries:
        same_model = (
            e.model_name == model_name
            and e.model_version == model_version
            and (e.model_id is None or e.model_id == model_id)
        )
        if same_model and _entry_matches(
            e, identity, record, horizon, horizon, target_pct, stop_pct, policy_code
        ):
            return e
    return None


def approved_plan(horizon: int | None) -> dict[str, Any]:
    """The approved rule of one horizon as `find_validated_for_model` takes it; all None when there is none."""
    policy = DEFAULT_POLICIES.get(horizon) if horizon is not None else None
    if policy is None or not policy.approved:
        return {"policy_code": None, "target_pct": None, "stop_pct": None, "half_out_pct": None}
    return {
        "policy_code": policy.code,
        "target_pct": policy.target_pct,
        "stop_pct": policy.stop_pct,
        "half_out_pct": policy.half_out_pct,
    }


def find_validated_for_model(
    entries: Iterable[ValidatedModel],
    model: Any,
    *,
    horizon: int,
    policy_code: str | None,
    target_pct: float | None,
    stop_pct: float | None,
    half_out_pct: float | None,
) -> ValidatedModel | None:
    """`find_validated` for a registry row and the plan stored with its score (V3-E-05). None as well when the plan
    is not recorded, is not the rule the model was trained on, or is not the approved policy it names: the same
    horizon, target, stop and half-out that `classify` asks of a Brain idea."""
    if policy_code is None or target_pct is None:
        return None
    policy = policy_for_rule(horizon, target_pct, stop_pct, half_out_pct)
    if policy is None or policy.code != policy_code:
        return None
    if not (same_rule(target_pct, model.target_return_pct) and same_rule(stop_pct, model.stop_return_pct)):
        return None
    return find_validated(
        entries,
        model_name=model.name,
        model_version=model.version,
        model_id=model.id,
        label_kind=model.label_kind,
        horizon=horizon,
        target_pct=target_pct,
        stop_pct=stop_pct,
        policy_code=policy_code,
    )


def classify(
    decision: Any,
    *,
    model_record: Mapping | None = None,
    run_policy: Mapping | None = None,
    validated: Iterable[ValidatedModel] | None = None,
) -> RecommendationStatus:
    """Classify one stored decision. `decision` is a `BrainDecision` row (or anything with the same attributes
    or keys); `model_record` is the run's `data_manifest["score_model"]`; `run_policy` is its
    `data_manifest["policy"]`. `validated` is for tests only: every surface uses the real list."""
    if _get(decision, "kind") != "idea":
        return RecommendationStatus(NOT_APPLICABLE, False)

    entries = tuple(research_config.validated_models() if validated is None else validated)
    pred = _get(decision, "prediction_horizon_days")
    plan_horizon = _get(decision, "horizon_days")
    values = _values(run_policy)
    reasons: list[Reason] = []

    # 1. The score's horizon against the plan's.
    if pred is None:
        reasons.append(
            Reason(
                HORIZON_UNKNOWN,
                "The forecast horizon of this score was not recorded, so it cannot be trusted",
            )
        )
    elif plan_horizon is None or pred != plan_horizon:
        why = horizon_refusal("The scoring model", pred, plan_horizon) if plan_horizon is not None else None
        reasons.append(
            Reason(
                HORIZON_MISMATCH,
                (why or "The plan's horizon is not recorded")
                + ": the score and the plan answer different questions",
            )
        )

    # 2. The plan's policy: the run's recorded numbers must be one approved policy.
    plan_target = plan_stop = plan_half = None
    plan_policy = None
    if values is not None:
        plan_target, plan_stop, plan_half = (
            values.get("target_pct"),
            values.get("stop_pct"),
            values.get("first_target_pct"),
        )
        plan_policy = policy_for_rule(plan_horizon, plan_target, plan_stop, plan_half)
    plan_code = plan_policy.code if plan_policy else None
    if plan_policy is None:
        reasons.append(
            Reason(
                POLICY_MISMATCH,
                "The plan's target, stop and horizon are not recorded as one approved trading rule",
            )
        )

    # The score must be the validated model's own: a combined score, or one of unrecorded origin, is a
    # different number from the one that was validated, even when the run names a validated model.
    if _get(decision, "score_source") != "model":
        reasons.append(
            Reason(
                SCORE_NOT_FROM_MODEL,
                "This score did not come from the model alone, so it was never validated",
            )
        )

    # 3. The scoring model, against the validated list.
    identity = _identity(decision, model_record)
    validated_entry: ValidatedModel | None = None
    if identity is None:
        reasons.append(Reason(MODEL_UNKNOWN, "The model that produced this score is not recorded"))
    else:
        name, version, mid = identity
        label = f"{name} {version}"
        same_model = [
            e
            for e in entries
            if e.model_name == name
            and e.model_version == version
            and (e.model_id is None or (mid is not None and e.model_id == mid))
        ]
        if not same_model:
            reasons.append(
                Reason(MODEL_NOT_VALIDATED, f"{label} has not been validated for any trading rule")
            )
        else:
            validated_entry = next(
                (
                    e
                    for e in same_model
                    if _entry_matches(
                        e, identity, model_record, pred, plan_horizon, plan_target, plan_stop, plan_code
                    )
                ),
                None,
            )
            if validated_entry is None and not any(r.code == POLICY_MISMATCH for r in reasons):
                reasons.append(
                    Reason(
                        POLICY_MISMATCH,
                        f"{label} was validated for a different horizon, target, stop or rule than this plan",
                    )
                )
        # The model's own trained rule against the plan's policy (shared with the horizon workflow).
        if plan_policy is not None and model_record:
            refusal = policy_refusal(
                label,
                model_record.get("target_return"),
                model_record.get("stop_return"),
                plan_policy,
                True,
            )
            if refusal and not any(r.code == POLICY_MISMATCH for r in reasons):
                reasons.append(Reason(POLICY_MISMATCH, refusal))

    if not reasons and validated_entry is not None:
        word = effective_word(decision)
        return RecommendationStatus(
            RECOMMENDATION,
            word == "TRADE",
            (),
            None,
            {
                "model_name": validated_entry.model_name,
                "model_version": validated_entry.model_version,
                "policy_code": validated_entry.policy_code,
                "evidence_path": validated_entry.evidence_path,
            },
        )
    if not reasons:  # unreachable by construction; anything unproven is research
        reasons.append(Reason(MODEL_NOT_VALIDATED, "This idea has not been validated"))
    return RecommendationStatus(
        RESEARCH_EXPERIMENT, False, tuple(reasons), _experiment_text(pred, plan_horizon)
    )


def _experiment_text(pred: int | None, plan_horizon: int | None) -> str:
    score = f"{pred}D-score" if pred is not None else "unknown-horizon score"
    plan = f"{plan_horizon}D-plan" if plan_horizon is not None else "unknown plan"
    return f"{score} / {plan} research experiment"


# ---- read-time helpers for the surfaces ------------------------------------------------------------------------


def run_records(run: Any) -> tuple[Mapping | None, Mapping | None]:
    """(score_model, policy) recorded in a run's data manifest; (None, None) for no run or an old run."""
    manifest = ((_get(run, "context") or {}) if run is not None else {}).get("data_manifest") or {}
    model = manifest.get("score_model")
    policy = manifest.get("policy")
    return (model if isinstance(model, Mapping) else None, policy if isinstance(policy, Mapping) else None)


def classify_in_run(decision: Any, run: Any) -> RecommendationStatus:
    model, policy = run_records(run)
    return classify(decision, model_record=model, run_policy=policy)


def contract_fields(decision: Any, status: RecommendationStatus, *, owner: bool = True) -> dict[str, Any]:
    """The fields every Brain idea object carries (API contract section 1)."""
    return {
        "prediction_horizon_days": _get(decision, "prediction_horizon_days"),
        "plan_horizon_days": _get(decision, "horizon_days"),
        "recommendation": status.as_dict(),
    }


def without_quantity_if_not_actionable(out: dict, status: RecommendationStatus) -> dict:
    """Contract section 2: a non-actionable idea has no quantity, for any user (owner included). Levels stay,
    labelled plan. Holdings (not_applicable) are untouched; nothing stored changes. Mutates and returns `out`."""
    if status.status != NOT_APPLICABLE and not status.actionable:
        out["qty"] = None
        out["levels_label"] = "plan"
    return out


def classify_with_db(db: Any, decision: Any) -> RecommendationStatus:
    """Classify a stored decision, loading its run for the recorded model and policy."""
    from swing_trade_ml.db.models.brain import BrainRun

    run = db.get(BrainRun, decision.run_id) if db is not None else None
    return classify_in_run(decision, run)


def refusal_text(symbol: str, status: RecommendationStatus) -> str:
    """Plain English for why an idea cannot be bought or approved."""
    why = "; ".join(r.text for r in status.reasons) or "it has not been validated"
    return f"{symbol} is a research experiment, not a recommendation ({why}), so nothing was bought."


def recommendation_ids(db: Any, decision_ids: Iterable[int]) -> set[int]:
    """Of these stored decision ids, the ones whose classification is `recommendation`. One batch for the
    decisions and one for their runs; a missing decision counts as not eligible (the cautious read)."""
    from sqlalchemy import select

    from swing_trade_ml.db.models.brain import BrainDecision, BrainRun

    ids = {int(i) for i in decision_ids if i is not None}
    if not ids:
        return set()
    decisions = list(db.execute(select(BrainDecision).where(BrainDecision.id.in_(ids))).scalars())
    run_ids = {d.run_id for d in decisions}
    runs = {r.id: r for r in db.execute(select(BrainRun).where(BrainRun.id.in_(run_ids))).scalars()}
    return {d.id for d in decisions if classify_in_run(d, runs.get(d.run_id)).status == RECOMMENDATION}


def unclassified() -> RecommendationStatus:
    """What a caller that holds no model or policy record gets: unproven, so a research experiment."""
    return RecommendationStatus(
        RESEARCH_EXPERIMENT,
        False,
        (Reason(MODEL_UNKNOWN, "The model and plan behind this idea were not looked up"),),
        "research experiment",
    )


def signal_fields(db: Any, signal: Any, cache: dict | None = None) -> dict[str, Any]:
    """The quantity and recommendation fields of one stored signal as an API shows it. A Brain signal that is
    not actionable has no quantity anywhere (`suggested_quantity` and `features["brain_qty"]` are None);
    every other strategy's signal is exactly as stored. The stored row is never changed."""
    status = classify_signal(db, signal.features, cache)
    quantity, features = signal.suggested_quantity, signal.features
    if status is not None and not status.actionable:
        quantity = None
        if "brain_qty" in features:
            features = {**features, "brain_qty": None}
    return {
        "suggested_quantity": quantity,
        "features": features,
        "recommendation": status.as_dict() if status is not None else None,
    }


def classify_signal(db: Any, features: Any, cache: dict | None = None) -> RecommendationStatus | None:
    """The status of the Brain idea a stored signal was made from (`features["brain_decision_id"]`, set by
    strategies/brain.py), or None when the signal is not a Brain signal. A Brain signal whose decision cannot
    be found is unproven, so a research experiment. `cache` (decision id -> status) saves repeat lookups."""
    decision_id = features.get("brain_decision_id") if isinstance(features, Mapping) else None
    if decision_id is None:
        return None
    if cache is not None and decision_id in cache:
        return cache[decision_id]
    from swing_trade_ml.db.models.brain import BrainDecision

    decision = db.get(BrainDecision, decision_id)
    status = classify_with_db(db, decision) if decision is not None else unclassified()
    if cache is not None:
        cache[decision_id] = status
    return status
