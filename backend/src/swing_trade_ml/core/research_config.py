# ruff: noqa: E501 (long explanatory lines)
"""Versioned research rules for each horizon (target, stop, window), and which horizons are research-only.

A version is immutable: its rules and its hash never change once written here. Changing a rule means adding a NEW
version and an owner-approved change of `ACTIVE_VERSION`; there is no switch, no environment value and no database
row that edits a version. Old records name the version they were made under, so they never move.

This holds research rules only. Trading limits, sizing, exits and the frozen trial protocols stay in code and tests
(see docs/architecture/TARGET-ARCHITECTURE-PROPOSAL.md section 7). Pure: imports nothing from the app.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType


class ResearchConfigError(ValueError):
    """An unknown version or horizon was asked for; nothing is guessed."""


@dataclass(frozen=True, slots=True)
class HorizonRule:
    horizon: int  # exchange sessions
    target_pct: float
    stop_pct: float
    half_out_pct: float | None
    max_sessions: int
    # True = a lane may score and record it for the owner; no customer screen and no Brain decision may use it.
    research_only: bool


@dataclass(frozen=True, slots=True)
class ResearchConfigVersion:
    version: str
    rules: tuple[HorizonRule, ...]

    @property
    def sha256(self) -> str:
        """A fingerprint of the rules, stored beside the version name on every record made under it."""
        body = [
            [r.horizon, r.target_pct, r.stop_pct, r.half_out_pct, r.max_sessions, r.research_only]
            for r in sorted(self.rules, key=lambda r: r.horizon)
        ]
        return hashlib.sha256(json.dumps([self.version, body], separators=(",", ":")).encode()).hexdigest()

    def rule(self, horizon: int) -> HorizonRule:
        for r in self.rules:
            if r.horizon == horizon:
                return r
        raise ResearchConfigError(f"version {self.version!r} has no rule for a {horizon}-session horizon")

    @property
    def horizons(self) -> tuple[int, ...]:
        return tuple(sorted(r.horizon for r in self.rules))


# The values are copies of rules pinned elsewhere (h05 protocol for 5D, lane slots for 10D and 15D); a test checks it.
HZ_RULES_V1 = ResearchConfigVersion(
    "hz-rules-v1",
    (
        HorizonRule(5, target_pct=0.02, stop_pct=0.04, half_out_pct=None, max_sessions=5, research_only=False),
        HorizonRule(10, target_pct=0.06, stop_pct=0.035, half_out_pct=None, max_sessions=10, research_only=True),
        HorizonRule(15, target_pct=0.08, stop_pct=0.04, half_out_pct=0.05, max_sessions=15, research_only=True),
    ),
)

# Read-only: a version cannot be added, replaced or removed at run time. A new version is a code change.
VERSIONS: Mapping[str, ResearchConfigVersion] = MappingProxyType({HZ_RULES_V1.version: HZ_RULES_V1})

# Selected by version name in code, never by a toggle. A change needs a new version and the owner's approval.
ACTIVE_VERSION = HZ_RULES_V1.version


def get_version(version: str) -> ResearchConfigVersion:
    try:
        return VERSIONS[version]
    except KeyError:
        raise ResearchConfigError(f"unknown research config version {version!r}") from None


def active() -> ResearchConfigVersion:
    return get_version(ACTIVE_VERSION)


def rule_for(horizon: int, version: str | None = None) -> HorizonRule:
    return (get_version(version) if version else active()).rule(horizon)


def is_research_only(horizon: int, version: str | None = None) -> bool:
    """True when the horizon may not feed a customer screen or a Brain decision under this version."""
    return rule_for(horizon, version).research_only


@dataclass(frozen=True, slots=True)
class ValidatedModel:
    """One scoring model, at one exact version, that the owner has accepted as validated for one decision rule.

    A Brain idea is a recommendation only if the model that scored it matches an entry here AND the entry's
    horizon, label kind, target, stop and policy code equal the plan's (services/recommendation_status.py).
    """

    model_name: str
    model_version: str
    model_id: int | None  # None = any row id of this name and version; a number must match the stored id
    horizon_days: int  # sessions the model forecasts; must equal the plan's horizon
    label_kind: str  # what the model was trained to predict (ml_models.label_kind)
    target_pct: float  # fractions: 0.08 = +8%
    stop_pct: float | None  # None = the model was trained with no stop
    policy_code: str  # the plan's policy, e.g. "h15-policy-v1" (brain/horizons/policy.py)
    evidence_path: str  # the committed evidence file that shows the model passed validation
    evidence_sha256: str  # fingerprint of that file
    approved_on: str  # ISO date of the owner's approval

    def as_dict(self) -> dict:
        return {
            "model_name": self.model_name,
            "model_version": self.model_version,
            "model_id": self.model_id,
            "horizon_days": self.horizon_days,
            "label_kind": self.label_kind,
            "target_pct": self.target_pct,
            "stop_pct": self.stop_pct,
            "policy_code": self.policy_code,
            "evidence_path": self.evidence_path,
            "evidence_sha256": self.evidence_sha256,
            "approved_on": self.approved_on,
        }


# The validated-model list. IMMUTABLE and versioned like HZ_RULES_V1: there is no switch, no environment value
# and no database row that adds an entry. Adding an entry is a code change that needs the owner's explicit
# approval, with the evidence file named in the entry. EMPTY today (2026-12-05): no model has been validated,
# so every stored Brain idea is a research experiment, never a recommendation.
VALIDATED_MODELS_V1: tuple[ValidatedModel, ...] = ()
VALIDATED_MODELS_VERSION = "validated-models-v1"

# Selected by name in code; a new list is a new constant plus the owner's approval, like ACTIVE_VERSION.
ACTIVE_VALIDATED_VERSION = VALIDATED_MODELS_VERSION
HORIZON_VALIDATION_KEYS = ("5", "10", "15")


def validated_models() -> tuple[ValidatedModel, ...]:
    return VALIDATED_MODELS_V1


def validated_models_sha256(models: tuple[ValidatedModel, ...] | None = None) -> str:
    """A fingerprint of the list, so a record can say which list it was judged against."""
    items = VALIDATED_MODELS_V1 if models is None else models
    body = [VALIDATED_MODELS_VERSION, [m.as_dict() for m in items]]
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def horizon_validation(models: tuple[ValidatedModel, ...] | None = None) -> dict[str, str]:
    """Per horizon: "validated" when at least one entry covers it, else "not_validated"."""
    items = VALIDATED_MODELS_V1 if models is None else models
    covered = {m.horizon_days for m in items}
    return {k: ("validated" if int(k) in covered else "not_validated") for k in HORIZON_VALIDATION_KEYS}
