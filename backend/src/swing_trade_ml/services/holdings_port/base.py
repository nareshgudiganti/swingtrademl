"""The HoldingsProvider port (#772): what any source of "what does the user own" must offer.

A provider is READ-ONLY. It hands back a snapshot of rows exactly as its source reports them (ISIN, symbol,
quantity, average price). It never places orders, never writes to the database and never decides which stock a
row is: `sync.sync_holdings` asks the identity resolver (`services.identity.resolve`) for the `security_id`.

Nothing here is wired into the app yet. Groww and Kite keep their own code until they are moved behind this
port on purpose (see docs/design/holdings-provider-port.md).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Protocol

COMPLETE = "complete"  # every row was read and is well formed: absent holdings may be treated as sold
PARTIAL = "partial"  # some rows were unreadable: nothing may be removed
EMPTY = "empty"  # the provider returned no rows: could be an outage, so nothing may be removed
SNAPSHOT_STATUSES = (COMPLETE, PARTIAL, EMPTY)


class HoldingsProviderError(Exception):
    """The provider could not be read. The message never carries a secret or a token."""


@dataclass(frozen=True)
class ProviderRow:
    """One holding as the provider reports it, before it is matched to a security."""

    quantity: Decimal
    average_price: Decimal | None = None
    isin: str | None = None
    symbol: str | None = None
    token: int | str | None = None
    exchange: str = "NSE"


@dataclass(frozen=True)
class HoldingsSnapshot:
    """Everything one provider said at one moment.

    `source` is the provider's name (the source column). `account_id` names the real account behind it, so two
    providers that both see the SAME account are not added together (see `consolidate`).
    """

    source: str
    account_id: str
    status: str
    as_of: datetime
    rows: tuple[ProviderRow, ...] = field(default_factory=tuple)


class HoldingsProvider(Protocol):
    name: str

    def fetch_holdings(self) -> HoldingsSnapshot:
        """Read the current holdings. No side effects; calling it twice gives the same answer."""
        ...
