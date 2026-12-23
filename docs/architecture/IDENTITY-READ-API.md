# Identity read API (#389): what Tracks B and C may rely on

Status: stable from `main` 90f0250 (PR #448). A contract test pins it: `backend/tests/test_identity_read_contract.py`.
Changing anything below means changing that test on purpose, and telling the lead first.

Import only from `swing_trade_ml.services.identity`. Do not read the identity tables directly.

## 1. Resolve a stock

```python
from swing_trade_ml.services.identity import resolve, get_ref

resolve(db, *, symbol=None, isin=None, token=None, exchange="NSE", on_date=None) -> int | None
get_ref(db, security_id, *, exchange="NSE", on_date=None) -> SecurityRef | None
```

`resolve` returns the permanent `security_id`, or `None`. It accepts any one of the three identifiers, or several.

| Rule | Meaning |
|---|---|
| Never writes | Safe in any read path. It never creates a security. |
| `None` on doubt | Unknown stock, malformed identifier, or identifiers that name different stocks all give `None`. Never a guess. |
| Several identifiers | They must agree. An identifier that is merely unknown is ignored when another one resolves. |
| `on_date` | `None` means today (IST). A symbol resolves through its dated history, so an old symbol resolves for the dates it was valid. If the symbol HAS history that does not cover the date, the answer is `None` (it was another company then). Only a symbol with no history at all falls back to the current instrument row. |
| Rename | The `security_id` does not change. Resolve the old symbol with an old `on_date`, the new one with a new date. |
| Re-issued Kite token | Another alias of the same security: `resolve(db, token=old)` and `resolve(db, token=new)` agree. |
| Normalising | Symbols and ISINs are upper-cased and trimmed first. A token may be an int or digits. A malformed ISIN, token or symbol returns `None`. |
| ISIN disagreement | If two records answer differently for one ISIN, the answer is `None`. |

```python
@dataclass(frozen=True)
class SecurityRef:
    id: int
    isin: str | None       # None until an ISIN source is loaded
    name: str | None
    exchange: str
    symbol: str | None     # the symbol valid on on_date; None when none is recorded for that date
    status: str            # "active" | "delisted"
```

`get_ref` returns `None` for an id that does not exist.

Tests without a database: `with identity.use_store(InMemoryStore()):` (`services.identity.memory`).
Passing `db=None` to `resolve` uses a store that knows nothing, so every call returns `None`.

## 2. Read score history

```python
from swing_trade_ml.services.identity import ledger

ledger.history(db, security_id, *, view="latest", horizon_days=None, source=None,
               since=None, until=None, written_by=None) -> list[ScoreLedger]   # oldest session first
```

| Rule | Meaning |
|---|---|
| `view="latest"` | The newest revision of each key. This is what a screen shows. |
| `view="first"` | Revision 1 of each key. This is the evidence for accuracy work. |
| `view="all"` | Every revision. |
| Key | session date, horizon, source, model name, model version. |
| Revisions | A re-run with a different value is revision 2, 3 and so on, `supersedes_id` pointing at the one it replaces. Nothing is updated or deleted (the database refuses it). The same value again is a no-op. |
| Gaps | A stock that was meant to be scored and was not is a row with `status = "missing"` and `score = None`. A session with no row at all means the stock was not in that scan's universe. Never read a missing score as 0. |
| `session_date` | The market session of the candle that was scored (IST), never the clock day of the call. |
| `written_by` | Optional, timezone-aware (a naive time raises `ValueError`). Only rows written by then (`scored_at <= written_by`) count, filtered before the view is resolved: "latest" is the newest revision known at that time, "first" never shows a revision written later, and a row first written later (a re-run, a late scan, a backfill) is absent, never a 0. `None` (the default) is the unfiltered read. V2-M02-T02 E1. |

`ScoreLedger` fields a reader may use: `security_id`, `session_date`, `horizon_days` (5, 10, 15 or `None` when
the model is unknown), `source` (`v1_scan`, `prediction`, `brain`, `catch_up`, `backfill`, `tracker`: the Groww Tracker's scoring of
followed stocks, scan_key `tracker:<session>`, never part of a scan's universe), `model_id` (or `None`),
`model_name`, `model_version` (empty text when not recorded), `score` (or `None`), `status` (`scored`, `missing`,
`stale`, `late`, `no_score`), `scan_key`, `revision`, `supersedes_id`, `input_cutoff`, `scored_at`, `run_ref`
(brain run id or prediction id when known, else `None`), `note` (the reason for a gap).

```python
ledger.session_state(db, security_ids, session_date, *, horizon_days, source=None, model_name=None,
                     written_by=None) -> dict[int, ScoreLedger | None]
```

`written_by` follows the same rule as in `history`; with it, `None` also means "nothing recorded by that time".

One call answers "what happened to each of these stocks in that session's scan, for ONE horizon". `horizon_days`
is required (5, 10, 15, or `None` for rows whose horizon is not known), so a 15-day score can never hide a 5-day gap;
pass `model_name` to tell two models of the same horizon apart. A `scored` row outranks a gap row
for the same stock and session; otherwise the newest revision wins. `None` means the stock was in no scan that
session. A row with `status` `missing` (the stock was in the scan and no score came out) or `stale` (its newest
candle is older than the scan's session; the row has no score and `note` names that candle date) is an explicit
gap. Never read a gap or `None` as 0. A stale stock's own score stays filed under its own older session.

Provenance on a row: `model_id`, `model_name`, `model_version` are set when the scan knew the model and are
empty or `None` when it did not (the brain stores no model identity, so brain rows leave them empty); `run_ref` is
the brain run id for `source = "brain"` rows; `horizon_days` is the model's horizon when known, else `None`.
Brain rows always have `horizon_days = None`: the brain stamps a frozen default of 15 on its scores even when the
model behind them is a 5-session one (#385), so the ledger does not carry that label until it is fixed.

Backfilled rows (`source = "backfill"`, copied from the old `stock_score_history`) may be dated a day late: the old
`as_of` was the clock day of the scan, not the market session. The data is not changed; read those dates with that
in mind and prefer `v1_scan` rows, which are filed under the session of the scored candle.

## 2b. Adapters for consumers that hold another key

```python
from swing_trade_ml.services.identity import consumers

consumers.security_for_instrument(db, instrument_id) -> int | None      # Discover, Portfolio positions
consumers.security_for_symbol(db, symbol, *, on=None, exchange="NSE") -> int | None
    # watchlist and Groww Tracker rows, fills, trades: pass the day the row refers to (date or datetime)
```

Both are read-only and return `None` on doubt. A row written under an old symbol resolves through a rename when
`on` is a date the old symbol was valid; today's date would not match it.

Writers (`ledger.append_score`, `append_missing`, `append_from_brain_run`, `backfill_from_stock_scores`, `writer.*`) are not part of this contract. Readers never call them.

## 3. What is NOT promised

- No `security_id` column exists yet on `instruments` or `user_watchlist_items`. Resolve by symbol or token.
- Account data (positions, tracking rows) is never part of an identity answer; join it per account in your own code.
- Horizon 10 and 15 histories exist only when a writer records them. 5-day recommendations need only 5.

## 4. As known at (V2-M02-T02 E2)

`GET /ml/stock-intelligence/{security_id}?as_known_at=<ISO time with zone>[&book=paper|live]` (service
`stock_intelligence.detail(now=T, known_by=T, book=...)`). No new route; without the parameter nothing changes. The time
must carry a zone and not be in the future (422). `book` defaults to "paper"; "live" needs the Brain routes' right
(`can_read_book`, else 403). Role rules are the route's own (owner; plan with "trademind" gets the 5-day member view).

| Field | Under `as_known_at` |
|---|---|
| record history / latest, score history, Brain history and latest | rows written by T only; a Brain run counts once finished by T, paper nightly of the given book only |
| session, window, freshness, `latest_close` / `latest_bar_date` | the session closed by T; no bar of a later session |
| market mode and sector | the newest nightly run of the book finished by T |
| data checks, corporate actions, flows, research context | already bounded by the session and by T (unchanged) |
| `evidence_status`, model `role` | computed from today's registry: shown as `not_as_of` / null, never as historical |
| `case_memory.count` | `null` (not stamped with a stored-at time) |
| `as_known_at` block | added: the time, the book, the `not_as_of` field list |

Daily bars and outcomes derived from them carry no stored-at stamp: they are cut at the session, not at the moment.
