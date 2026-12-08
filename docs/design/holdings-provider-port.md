# Holdings provider port (#772)

Status: design plus a fake and contract tests. Nothing in the live app uses it. Groww work is parked by the
owner, and no Groww, Kite or `holdings_sync.py` code changes here. No migration.

Source: target architecture section 5 (ports and adapters), section 8 scenarios 9 and 10.

## What it is

One small read-only interface, so a new source of "what the user owns" needs only an adapter, and several
sources can be shown as one holdings view without counting a share twice.

Code: `backend/src/swing_trade_ml/services/holdings_port/`

| File | Role |
|---|---|
| `base.py` | `HoldingsProvider` Protocol (`name`, `fetch_holdings()`), `ProviderRow`, `HoldingsSnapshot`, status values |
| `sync.py` | `sync_holdings(db, provider, book)`: idempotent sync keyed by `security_id` |
| `book.py` | `HoldingsBook` (one row per source and security, the future table) and `consolidate()` |
| `fake.py` | `FakeHoldingsProvider`, no network |

Tests: `backend/tests/test_holdings_provider_port.py` (contract tests run against every provider listed in
`PROVIDER_FACTORIES`, then sync, duplicate-prevention and two-provider consolidation tests).

## The rules

1. **Read-only.** A provider returns a snapshot. It never places orders and never writes.
2. **The provider does not decide which stock a row is.** `sync_holdings` calls
   `services.identity.resolve(isin, symbol, token)`. A row that does not resolve (or whose identifiers
   disagree) is returned in `SyncResult.unresolved` and never stored.
3. **Keyed by `security_id`, with a source column.** One row per (source, account, security), so two accounts
   that share a source name never overwrite or delete each other. Rows of one snapshot that resolve to the same
   security are merged (quantity adds; the average price is cost over priced quantity, so row order never
   matters). A merged quantity of 0 is not stored; a negative quantity is `rejected`.
4. **Idempotent.** Syncing the same snapshot again changes nothing except `last_seen`, which is moved forward
   on every successful read. `as_of` means "when the values last changed"; freshness is decided on `last_seen`.
   Snapshot times must be timezone-aware, and symbols are looked up on the snapshot's Indian calendar day.
5. **Only a COMPLETE snapshot with rows can remove a holding**, and only from the same source AND account.
   PARTIAL, a failed read, or any unresolved or rejected row removes nothing, and the read is recorded as
   PARTIAL. A snapshot with no rows is EMPTY whatever it says. Clearing a sold-out account therefore needs an
   explicit, owner-approved path, which is NOT built. Decisions only move toward caution.
   A COMPLETE read whose rows all come to quantity 0 is also treated as EMPTY (it never clears an account);
   a read with at least one positive row still removes the rows that went to 0. A read older than the newest
   one already recorded for that source and account is `stale`: nothing is written.
6. **No double counting; the freshest complete source is the truth for an account.** `account_id` names the
   real account. For each account the whole holdings list comes from the source with the latest COMPLETE read,
   so a stock sold there does not come back from an older source. Other sources fill in only while no source
   has a COMPLETE read for that account (then the most recently seen row for each stock wins). Different
   accounts add up.

## How the existing code would adopt it later

### Groww (`services/groww/*`)

| Today | As an adapter |
|---|---|
| `groww/client.fetch_holdings()` returns dicts with `isin`, `trading_symbol`, `quantity`, `average_price` | `GrowwHoldingsProvider.fetch_holdings()` wraps it and maps each dict to a `ProviderRow` |
| `groww/sync.classify(rows)` gives complete, partial or empty | becomes `HoldingsSnapshot.status` (the same three words) |
| `match_rows` matches by Groww alias on ISIN, then by symbol (confirmed, suggested, needs review) | replaced by `identity.resolve`; "suggested" and "needs review" stay a Groww-side review step, so only confirmed matches reach the book |
| `GrowwSync` rows and the tracker tables | stay as the history and review record; the book is the read model |
| the Redis lock around a sync | stays in the caller; the port needs none |

`account_id` for Groww: a stable id of the linked account (not a credential).

### Kite (`brokers/kite.py`, `services/holdings_sync.py`)

| Today | As an adapter |
|---|---|
| `KiteBroker.get_holdings(db)` returns Kite dicts (`tradingsymbol`, `quantity`, `t1_quantity`, `average_price`, `isin`) | `KiteHoldingsProvider` maps them; quantity is `quantity + t1_quantity` (the `held_quantity` rule) so a fresh buy is not read as sold |
| `held_symbols` then `close_positions_no_longer_held` closes OPEN positions | stays as is. It is order-adjacent behaviour and is NOT part of this port |

The adapter calls only the read method, never an order method. A Kite login stays a prod-only action, so the
adapter never triggers one.

## What is deliberately not here

- No table or migration. The later table would be `holdings` (`security_id`, `source`, `account_id`, `quantity`,
  `average_price`, `as_of`, `last_seen`) plus a read log per (`source`, `account_id`), with a unique key on (`source`, `account_id`, `security_id`). It needs owner
  approval, because it is a schema change.
- No scheduler, route or UI. Wiring, per-provider on/off toggles and the reports that read `consolidate()` come
  with the first real adapter.
- No change to sizing, limits, exits or order placement.

## Adding a provider

1. Write an adapter returning `HoldingsSnapshot` (set `status` honestly, and `account_id`).
2. Add a factory to `PROVIDER_FACTORIES` in the test file. The contract tests then run against it.
3. Any change to what a provider may do (for example writing) is an architecture change and needs the owner.
