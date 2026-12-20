"""V2-M03-T04 slice S-C: plain-English descriptions of the model inputs. Read-only; no DB needed."""

from __future__ import annotations

import re

from swing_trade_ml.brain.lanes import r4_5d, r4_d1a
from swing_trade_ml.ml import sector_features
from swing_trade_ml.ml.features import FEATURE_COLUMNS
from swing_trade_ml.services import feature_glossary as g

NOT_YET = "No description yet"

# Words an owner who is not a finance or ML expert should not meet undefined.
JARGON = re.compile(r"\b(alpha|beta|sharpe|logit|gradient|hyperparameter|regress|z-score|AUC|PSI)\b", re.I)
# Words that claim a prediction or advice.
CLAIMS = re.compile(
    r"\b(predicts?|guarantees?|will rise|will fall|profitable|buy signal|sell signal)\b", re.I
)


def _every_stored_model_input() -> set[str]:
    """Every input name a stored model can carry: today's list, the pinned 46/53 research sets, the sector set."""
    names = set(FEATURE_COLUMNS) | set(r4_5d.FEATURE_NAMES) | set(r4_d1a.FEATURE_NAMES)
    return names | set(sector_features.FEATURE_NAMES)


def test_every_input_a_stored_model_uses_has_a_description() -> None:
    missing = sorted(n for n in _every_stored_model_input() if g.describe_feature(n) is None)
    assert missing == []


def test_glossary_has_no_stale_entries() -> None:
    assert sorted(set(g.DESCRIPTIONS) - _every_stored_model_input()) == []


def test_descriptions_are_plain_and_make_no_claims() -> None:
    for name, text in g.DESCRIPTIONS.items():
        assert isinstance(text, str) and 20 <= len(text) <= 300, name
        assert not JARGON.search(text), (name, text)
        assert not CLAIMS.search(text), (name, text)
        assert text.endswith("."), name


def test_unknown_name_is_none_not_guessed() -> None:
    assert g.describe_feature("not_a_real_input") is None
    assert g.describe_feature("") is None
    assert g.describe_feature(None) is None  # type: ignore[arg-type]
    assert g.describe_feature(7) is None  # type: ignore[arg-type]


def test_describe_inputs_keeps_order_and_marks_unknown() -> None:
    out = g.describe_inputs(["rsi_14", "mystery", "streak"])
    assert [o["name"] for o in out] == ["rsi_14", "mystery", "streak"]
    assert out[0]["description"] == g.DESCRIPTIONS["rsi_14"]
    assert out[1]["description"] == NOT_YET
    assert out[2]["described"] is True and out[1]["described"] is False


def test_describe_inputs_handles_missing_or_bad_lists() -> None:
    assert g.describe_inputs(None) == []
    assert g.describe_inputs([]) == []
    assert g.describe_inputs("rsi_14") == []  # a bare string is not a list of names
    out = g.describe_inputs(["rsi_14", 3, None, "rsi_14"])
    assert [o["name"] for o in out] == ["rsi_14"]  # non-text dropped, repeats dropped
