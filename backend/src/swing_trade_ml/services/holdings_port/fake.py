"""A provider with no network: you give it rows, it hands back a snapshot. For tests and contracts."""

from __future__ import annotations

from datetime import UTC, datetime

from swing_trade_ml.services.holdings_port.base import (
    COMPLETE,
    HoldingsProviderError,
    HoldingsSnapshot,
    ProviderRow,
)


class FakeHoldingsProvider:
    def __init__(
        self,
        name: str = "fake",
        account_id: str = "acct-1",
        rows: list[ProviderRow] | None = None,
        status: str = COMPLETE,
        as_of: datetime | None = None,
    ) -> None:
        self.name = name
        self.account_id = account_id
        self.rows = list(rows or [])
        self.status = status
        self.as_of = as_of or datetime(2026, 12, 8, 10, 0, tzinfo=UTC)
        self.fail = False

    def fetch_holdings(self) -> HoldingsSnapshot:
        if self.fail:
            raise HoldingsProviderError("fake provider is down")
        return HoldingsSnapshot(self.name, self.account_id, self.status, self.as_of, tuple(self.rows))
