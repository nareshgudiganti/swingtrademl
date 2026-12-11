# ruff: noqa: E501 (long plain-English test text)
"""#258 verification: facts the interface inventory states about the broker port and the holdings port.

Pure checks on the source and the classes (no database, no orders, fictional data). They add evidence for two
claims `docs/verification/258-interfaces-inventory.md` makes and `test_inventory_258_interfaces.py` does not pin:
the paper and live brokers expose the SAME port, and the broker-neutral holdings port is not used by the live app.
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

from swing_trade_ml.brokers.base import Broker
from swing_trade_ml.brokers.kite import KiteBroker
from swing_trade_ml.brokers.paper import PaperBroker

PKG = Path(__file__).resolve().parents[1] / "src" / "swing_trade_ml"


def _abstract_methods() -> set[str]:
    return {
        name for name, member in inspect.getmembers(Broker) if getattr(member, "__isabstractmethod__", False)
    }


def test_the_broker_port_has_a_known_set_of_abstract_methods():
    """The port the execution layer talks to: placing, cancelling, status, positions, margins, prices, history."""
    assert _abstract_methods() == {
        "place_order",
        "cancel_order",
        "get_order_status",
        "get_positions",
        "get_margins",
        "get_ltp",
        "get_historical_data",
    }


def test_paper_and_live_brokers_implement_every_port_method_with_the_same_parameters():
    """Swapping the paper broker for the live one (a deliberate, latched switch) must not change a call's shape."""
    for name in sorted(_abstract_methods()):
        port = list(inspect.signature(getattr(Broker, name)).parameters)
        for cls in (PaperBroker, KiteBroker):
            method = getattr(cls, name)
            assert not getattr(method, "__isabstractmethod__", False), (
                f"{cls.__name__}.{name} is still abstract"
            )
            assert list(inspect.signature(method).parameters) == port, (
                f"{cls.__name__}.{name} differs from the port"
            )


def test_each_broker_declares_its_own_mode():
    """The paper broker is `paper`, the live one `live`: the app tells them apart by this, never by guessing."""
    assert PaperBroker.mode != KiteBroker.mode
    assert {PaperBroker.mode, KiteBroker.mode} == {"paper", "live"}


def test_the_holdings_port_is_not_used_by_the_live_app_yet():
    """The inventory records the broker-neutral holdings port as design and fake only. If the app starts importing
    it, this fails: update the inventory (and the owner-visible flow) in the same change."""
    users = []
    for path in PKG.rglob("*.py"):
        rel = path.relative_to(PKG).as_posix()
        if rel.startswith("services/holdings_port/"):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = []
            if isinstance(node, ast.ImportFrom):
                names = [node.module or ""] + [a.name for a in node.names]
            elif isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            if any("holdings_port" in n for n in names):
                users.append(rel)
    assert users == [], users
