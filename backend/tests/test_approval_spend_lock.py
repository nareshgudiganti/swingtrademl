"""#592: spending an approval takes a per-approval lock before the used-once check (pure, no database)."""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from swing_trade_ml.ml import promotion


def test_lock_key_is_stable_distinct_and_63_bit():
    assert promotion.approval_lock_key(7) == promotion.approval_lock_key(7)
    assert promotion.approval_lock_key(7) != promotion.approval_lock_key(8)
    assert 0 <= promotion.approval_lock_key(7) < 2**63


def test_use_approval_locks_before_the_used_check():
    events: list[str] = []
    db = MagicMock()
    db.get_bind.return_value.dialect.name = "postgresql"
    row = SimpleNamespace(
        action=promotion.APPROVAL_ACTION,
        after={"kind": "promote"},
        target_id="5",
        ts=datetime.now(UTC),
        actor_user_id=None,
    )
    db.get.return_value = row

    def execute(stmt, *a, **k):
        sql = str(stmt)
        events.append("lock" if "pg_advisory_xact_lock" in sql else "used_check")
        result = MagicMock()
        result.scalar_one_or_none.return_value = 99  # already used
        return result

    db.execute.side_effect = execute
    with pytest.raises(promotion.PromotionError, match="already been used"):
        promotion.use_approval(db, 1, kind="promote", target=5)
    assert events[:2] == ["lock", "used_check"]


def test_no_lock_statement_on_other_databases():
    db = MagicMock()
    db.get_bind.return_value.dialect.name = "sqlite"
    promotion._lock_approval(db, 1)
    db.execute.assert_not_called()


def test_cli_m06_on_refused_switch_rolls_back_the_approval_row(monkeypatch, capsys):
    from contextlib import contextmanager

    from swing_trade_ml import cli
    from swing_trade_ml.brain import service

    db = MagicMock()

    @contextmanager
    def scope():
        yield db

    monkeypatch.setattr("swing_trade_ml.db.session.session_scope", scope)
    monkeypatch.setattr(promotion, "approve_m06_on", lambda *a, **k: None)

    def refuse(*a, **k):
        raise service.UnknownModuleError("nope")

    monkeypatch.setattr(service, "set_mode", refuse)
    args = argparse.Namespace(brain_command="set", module_id="M06", mode="on", approval_id=3)
    assert cli.cmd_brain(args) == 1
    db.rollback.assert_called_once()
