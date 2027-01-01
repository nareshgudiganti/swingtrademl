"""Daily operations digest: GET only, owner or a read_ops / read_all service key.

See services/ops_digest.py for what it contains and, deliberately, what it leaves out.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, status

from swing_trade_ml.api.deps import DbSession, PlanAccessDep, Principal, get_principal, traded_stocks_hidden
from swing_trade_ml.services import (
    ops_digest,
    scan_evidence,
    scoring_coverage,
    snapshot_evidence,
    source_freshness,
    source_reconciliation,
    support_bundle,
)

OPS_SCOPES = frozenset({"read_ops", "read_all"})


async def _owner_or_ops_key(principal: Annotated[Principal, Depends(get_principal)]) -> Principal:
    """Owner (login or the shared key) or an ops-capable service key. NOT a tester or member, even
    while plans are off, so the digest never reaches anyone else."""
    if principal.is_owner or principal.service_scope in OPS_SCOPES:
        return principal
    raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the owner or an ops service key can read this.")


async def _owner_only(principal: Annotated[Principal, Depends(get_principal)]) -> Principal:
    """The support bundle is for the owner alone: not a tester, a member or an ops service key."""
    if principal.is_owner:
        return principal
    raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the owner can read the support bundle.")


router = APIRouter(prefix="/ops", tags=["ops"], dependencies=[Depends(_owner_or_ops_key)])


_HIDDEN = "hidden"


def _without_traded_stocks(trading: dict[str, Any]) -> dict[str, Any]:
    """The same counts and list lengths, with no stock named (a broker's message can name it too)."""
    hide = {"symbol": _HIDDEN, "message": _HIDDEN}
    out = dict(trading)
    for key in ("orders_failed", "positions_opened_today", "positions_closed_today"):
        out[key] = [
            {k: hide.get(k, v) for k, v in row.items()} if isinstance(row, dict) else _HIDDEN
            for row in trading[key]
        ]
    return out


@router.get("/digest")
def digest(
    db: DbSession, principal: Annotated[Principal, Depends(get_principal)], access: PlanAccessDep
) -> dict[str, Any]:
    out = ops_digest.build_digest(db, owner=principal.is_owner)
    if not traded_stocks_hidden(principal, access):
        return out
    # The day's trading counts stay, without the stocks. The day's ideas stay too, without what was done with
    # them: not even how many were bought, because beside a single idea that names the stock.
    if "error" not in out["trading_paper"]:
        out["trading_paper"] = _without_traded_stocks(out["trading_paper"])
    if "error" not in out["v1_scan"]:
        ideas = [{**b, "executed": None, "blocked_because": None} for b in out["v1_scan"]["top_buy_signals"]]
        out["v1_scan"] = {**out["v1_scan"], "executed_today": None, "top_buy_signals": ideas}
        if last := out["v1_scan"].get("last_scan_result"):
            out["v1_scan"]["last_scan_result"] = {**last, "executed": None}
    return out


@router.get("/data-freshness")
def data_freshness(db: DbSession) -> dict[str, Any]:
    """Every market-data source judged at its own publication time (#259): ok, expected_lag, stale,
    incomplete or unavailable. An expected one-day lag is not a failure. Read only."""
    sources = source_freshness.evaluate(db)
    return {
        "sources": sources,
        "needs_a_look": [s["key"] for s in sources if s["state"] in source_freshness.NEEDS_A_LOOK],
    }


@router.get("/scoring-coverage")
def scoring_coverage_report(db: DbSession) -> dict[str, Any]:
    """Intended stocks, stocks with a price, stocks scored, stale and missing scores, per model and tier, with
    each model's latest successful scoring time (#259). "Checked" is never shown as "scored". Read only."""
    return scoring_coverage.build(db)


@router.get("/scan-evidence", dependencies=[Depends(_owner_only)])
def scan_evidence_read(db: DbSession, day: Annotated[date, Query()]) -> dict[str, Any]:
    """What is stored about one day's 15:45 scan, with "Not recorded" for what is not (V2-M01-T03 S1).
    Owner only, GET only, reads only; nothing past is rebuilt as if it were stored."""
    now = datetime.now(UTC).astimezone(ZoneInfo("Asia/Kolkata"))
    if day > now.date():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "That day has not happened yet.")
    return scan_evidence.build(db, day, now)


@router.get("/source-reconciliation", dependencies=[Depends(_owner_only)])
def source_reconciliation_read(db: DbSession, day: Annotated[date, Query()]) -> dict[str, Any]:
    """Kite close against the NSE file close for one day: agree, disagree or unknown, unknown by default
    (V2-M01-T09 S1). Owner only, GET only, reads only, display only."""
    now = datetime.now(UTC).astimezone(ZoneInfo("Asia/Kolkata"))
    if day > now.date():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "That day has not happened yet.")
    return source_reconciliation.build(db, day, now)


@router.get("/snapshot-evidence", dependencies=[Depends(_owner_only)])
def snapshot_evidence_read(
    db: DbSession,
    run_id: Annotated[str, Query(min_length=1, max_length=40)],
    symbol: Annotated[str, Query(min_length=1, max_length=64)],
) -> dict[str, Any]:
    """What is stored about the saved inputs behind one brain decision, with "Not recorded" for what is not
    (V2-M01-T04 R0). Owner only, GET only, reads only; a replaced or removed row is "not kept", never replaced
    by the newer row's values."""
    out = snapshot_evidence.build(db, run_id, symbol.strip().upper())
    if out is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No brain run with that id.")
    return out


@router.get("/support-bundle", dependencies=[Depends(_owner_only)])
def support_bundle_read(db: DbSession) -> dict[str, Any]:
    """Owner-only, read-only: deployed commit, service health, active models, last backup record and a
    sanitised error summary. Unreadable checks say "unavailable". See services/support_bundle.py."""
    return support_bundle.build_bundle(db)
