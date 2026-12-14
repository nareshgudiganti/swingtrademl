"""Owner/admin command line for the identity writers that have no job (#389):

    python -m swing_trade_ml.services.identity.admin backfill-instruments [--exchange NSE] [--dry-run]
    python -m swing_trade_ml.services.identity.admin backfill-scores [--since YYYY-MM-DD] [--dry-run]
    python -m swing_trade_ml.services.identity.admin brain-run RUN_ID [--dry-run]
    python -m swing_trade_ml.services.identity.admin score-coverage [--since YYYY-MM-DD]   (read only)
    python -m swing_trade_ml.services.identity.admin link-rename --old OLD --new NEW --from YYYY-MM-DD

What each does: `backfill-instruments` gives every equity instrument a security (idempotent);
`backfill-scores` copies the old one-row-a-day score history into the ledger as `backfill` rows;
`brain-run` records one finished brain run's decisions in the ledger with the run id as provenance;
`score-coverage` only COUNTS how many old score rows the ledger already covers (is a backfill needed?);
`link-rename` (R02-T04, #960) joins a renamed stock that came with a NEW Kite token to its existing security:
NEW and its token become that security's from the date given, OLD ends the day before. It refuses, writing
nothing, when the new token already belongs to a security with its own history. The old instruments row stays
in v1, and re-linking it (any backfill or nightly) never reopens OLD (#982). A rename BACK to OLD therefore is
not followed by itself when that leftover row is involved: run `link-rename --old NEW --new OLD --from DATE`.

Safety, in plain words:
* It refuses to run unless the database is a local `*_test` database, OR the command carries
  `--owner-approved` (the owner's explicit say-so for any other database). The refusal never prints the URL.
* It is never scheduled and no job calls it. It prints counts only.
* `--dry-run` does the work and then rolls it back, so the counts can be seen first.
* It writes only identity and ledger rows; it never touches orders, positions, signals or the brain.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from datetime import date, timedelta

REFUSED = 2
FAILED = 1


class NotFoundError(Exception):
    """link-rename: the old symbol or the new instruments row is not there (nothing was written)."""


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m swing_trade_ml.services.identity.admin", description=__doc__
    )
    parser.add_argument(
        "--owner-approved",
        action="store_true",
        help="run against a database that is not a local *_test one (the owner's explicit approval)",
    )
    parser.add_argument("--dry-run", action="store_true", help="do the work, print the counts, roll it back")
    sub = parser.add_subparsers(dest="command", required=True)
    inst = sub.add_parser("backfill-instruments", help="give every equity instrument a security")
    inst.add_argument("--exchange", default="NSE")
    scores = sub.add_parser("backfill-scores", help="copy stock_score_history into the ledger (backfill)")
    scores.add_argument("--since", type=date.fromisoformat, default=None)
    cover = sub.add_parser(
        "score-coverage", help="read only: how many old score rows the ledger already covers"
    )
    cover.add_argument("--since", type=date.fromisoformat, default=None)
    brain = sub.add_parser("brain-run", help="record one finished brain run in the ledger")
    brain.add_argument("run_id")
    rename = sub.add_parser(
        "link-rename", help="join a renamed stock with a new Kite token to its existing security"
    )
    rename.add_argument("--old", required=True, help="the symbol before the rename")
    rename.add_argument("--new", required=True, help="the symbol after the rename (its new instruments row)")
    rename.add_argument(
        "--from", dest="effective_from", required=True, type=date.fromisoformat, help="first day of NEW"
    )
    rename.add_argument("--exchange", default="NSE")
    return parser


def check_database(url: str, environ: dict[str, str], owner_approved: bool) -> None:
    """Raise RuntimeError (never showing the URL) unless this database may be written."""
    from swing_trade_ml.core import db_guard

    if owner_approved:
        return
    db_guard.assert_local_test_database(url)
    db_guard.assert_no_connection_overrides(environ)


def _run(args: argparse.Namespace) -> dict[str, int]:
    from swing_trade_ml.db.session import SessionLocal
    from swing_trade_ml.services.identity import ledger, writer

    db = SessionLocal()
    try:
        if args.command == "backfill-instruments":
            counts = writer.backfill_instruments(db, exchange=args.exchange)
        elif args.command == "backfill-scores":
            counts = ledger.backfill_from_stock_scores(db, since=args.since)
        elif args.command == "score-coverage":
            from swing_trade_ml.services.identity import coverage

            counts = coverage.stock_scores_in_ledger(db, since=args.since)
        elif args.command == "link-rename":
            counts = _link_rename(db, args)
        else:
            counts = {"written": ledger.append_from_brain_run(db, args.run_id)}
        if args.dry_run:
            db.rollback()
        else:
            db.commit()
        return counts
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _link_rename(db, args: argparse.Namespace) -> dict[str, int]:
    from sqlalchemy import select

    from swing_trade_ml.db.models.market import Instrument
    from swing_trade_ml.services.identity import normalize_symbol, resolve, writer

    day_before = args.effective_from - timedelta(days=1)
    old_id = resolve(db, symbol=args.old, exchange=args.exchange, on_date=day_before)
    if old_id is None:
        raise NotFoundError(f"{args.old} is not a known {args.exchange} symbol on {day_before}")
    new = db.scalar(
        select(Instrument).where(
            Instrument.exchange == args.exchange, Instrument.tradingsymbol == normalize_symbol(args.new)
        )
    )
    if new is None:
        raise NotFoundError(f"no {args.exchange} instruments row for {args.new}")
    return writer.link_rename(db, old_id, new, args.effective_from)


def main(
    argv: Sequence[str] | None = None,
    *,
    database_url: str | None = None,
    environ: dict[str, str] | None = None,
) -> int:
    args = _parser().parse_args(argv)
    if database_url is None:
        from swing_trade_ml.core.config import settings

        database_url = settings.DATABASE_URL
    try:
        check_database(database_url, dict(os.environ if environ is None else environ), args.owner_approved)
    except RuntimeError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return REFUSED
    from swing_trade_ml.services.identity.writer import IdentityConflictError

    try:
        counts = _run(args)
    except (IdentityConflictError, NotFoundError) as exc:  # nothing was written: _run rolled it back
        print(f"refused, nothing saved: {exc}", file=sys.stderr)
        return FAILED
    if counts.get("skipped"):
        print(
            f"warning: {counts['skipped']} row(s) were skipped because the stock's symbol belongs to a "
            "different company; nothing was guessed. They need a manual look."
        )
    suffix = " (dry run: nothing was saved)" if args.dry_run else ""
    print(f"{args.command}: " + ", ".join(f"{k}={v}" for k, v in counts.items()) + suffix)
    return 0


if __name__ == "__main__":
    sys.exit(main())
