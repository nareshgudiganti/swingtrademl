"""Operational CLI — the setup and maintenance tasks that are awkward over HTTP.

swingtrade init-db
swingtrade create-user --username admin --password "a long passphrase here" --role owner
swingtrade sync-instruments
swingtrade sync-context-indices
swingtrade backfill --days 1825
swingtrade train --algorithm lightgbm
swingtrade promote 42 --approval-id 7   (approval recorded by the signed-in owner: POST /ml/approvals)
swingtrade rollback 41 --approval-id 8
swingtrade scan
swingtrade status
swingtrade brain modules | set M02 off | run [--as-of 2026-09-15] | replay-week [--days 5] |
    validate-week [--days 5] | replay-score [--days 20] | rescore-learning [--since 2026-09-01] |
    why RELIANCE |
    learn [--since 2026-09-01] |
    phase-b --candidate B1 [--dry-run]
swingtrade brain strategy-create | shadow-scan
"""

from __future__ import annotations

import argparse
import sys

from swing_trade_ml.core.logging import configure_logging, get_logger

# Windows' console defaults to the system codepage (cp1252/cp437), which
# cannot encode the checkmark/cross glyphs used for CLI feedback below — that
# raises UnicodeEncodeError and makes an otherwise-successful command look
# like it crashed. Force UTF-8 on stdout/stderr regardless of platform.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

configure_logging()
log = get_logger("cli")


def cmd_init_db(args: argparse.Namespace) -> int:
    from swing_trade_ml.db.session import init_database

    init_database()
    print("✅ Database schema is up to date")
    return 0


def _find_user(db, username: str):
    from sqlalchemy import select

    from swing_trade_ml.db.models.session import User

    user = db.execute(select(User).where(User.username == username)).scalar_one_or_none()
    if user is None:
        raise LookupError(f"No user '{username}'")
    return user


def role_audit_rows(db) -> list[dict]:
    from sqlalchemy import select

    from swing_trade_ml.db.models.session import User

    users = db.execute(select(User).order_by(User.id)).scalars().all()
    return [
        {
            "id": u.id,
            "username": u.username,
            "auth_provider": u.auth_provider,
            "active": u.is_active,
            "role": u.role,
            "is_superuser": u.is_superuser,
            "last_login_at": u.last_login_at,
            "mismatch": u.is_superuser != (u.role == "owner"),
        }
        for u in users
    ]


def apply_role(db, username: str, role: str, reason: str) -> str:
    from sqlalchemy import func, select

    from swing_trade_ml.db.models.session import ROLES, User
    from swing_trade_ml.services import audit

    if role not in ROLES:
        raise ValueError(f"Role must be one of {', '.join(ROLES)}")
    user = _find_user(db, username)
    before = user.role
    if before == "owner" and role != "owner":
        owners = db.execute(
            select(func.count()).select_from(User).where(User.role == "owner", User.is_active)
        ).scalar_one()
        if owners <= 1:
            raise ValueError("Refusing: this is the last owner account")
    user.role = role
    db.flush()
    audit.record(
        db,
        "user.role_change",
        actor_label="cli",
        target_type="user",
        target_id=user.id,
        before={"role": before},
        after={"role": role, "reason": reason},
    )
    return f"{username}: {before} -> {role}. Their open sessions have ended."


def apply_disable(db, username: str, reason: str) -> str:
    from sqlalchemy import func, select

    from swing_trade_ml.db.models.session import User
    from swing_trade_ml.services import audit

    user = _find_user(db, username)
    if user.role == "owner" and user.is_active:
        owners = db.execute(
            select(func.count()).select_from(User).where(User.role == "owner", User.is_active)
        ).scalar_one()
        if owners <= 1:
            raise ValueError("Refusing: this is the last owner account")
    user.is_active = False
    user.token_version = (user.token_version or 0) + 1
    audit.record(
        db,
        "user.disable",
        actor_label="cli",
        target_type="user",
        target_id=user.id,
        before={"active": True},
        after={"active": False, "reason": reason},
    )
    return f"{username} can no longer sign in."


def apply_unlock(db, username: str) -> str:
    from swing_trade_ml.services import audit

    user = _find_user(db, username)
    user.locked_until, user.failed_login_count = None, 0
    audit.record(db, "user.unlock", actor_label="cli", target_type="user", target_id=user.id)
    return f"{username} can sign in again."


def apply_revoke(db, username: str) -> str:
    from swing_trade_ml.services import audit

    user = _find_user(db, username)
    user.token_version = (user.token_version or 0) + 1
    audit.record(db, "user.revoke_sessions", actor_label="cli", target_type="user", target_id=user.id)
    return f"Every session of {username} has ended."


def cmd_create_user(args: argparse.Namespace) -> int:
    from sqlalchemy import select

    from swing_trade_ml.core.password_policy import check_password
    from swing_trade_ml.core.security import hash_password
    from swing_trade_ml.db.models.session import User
    from swing_trade_ml.db.session import session_scope

    problems = check_password(args.password, email=args.email)
    if problems:
        print("❌ " + " ".join(problems))
        return 1
    with session_scope() as db:
        if db.execute(select(User).where(User.username == args.username)).scalar_one_or_none():
            print(f"❌ User '{args.username}' already exists")
            return 1
        db.add(
            User(
                username=args.username,
                email=args.email,
                hashed_password=hash_password(args.password),
                is_active=True,
                role=args.role,
            )
        )
    print(f"✅ Created user '{args.username}'")
    return 0


def cmd_audit_roles(args: argparse.Namespace) -> int:
    from swing_trade_ml.db.session import session_scope

    with session_scope() as db:
        for r in role_audit_rows(db):
            flag = "  ⚠ role/superuser disagree" if r["mismatch"] else ""
            print(
                f"{r['id']:>4}  {r['username']:<28} {r['auth_provider']:<7} "
                f"{'active' if r['active'] else 'DISABLED':<8} role={r['role']:<7} last={r['last_login_at']}{flag}"
            )
    print("Nothing was changed. Use set-role / disable-user after the owner approves.")
    return 0


def _run(fn, *a) -> int:
    from swing_trade_ml.db.session import session_scope

    try:
        with session_scope() as db:
            print(f"✅ {fn(db, *a)}")
        return 0
    except (ValueError, LookupError) as exc:
        print(f"❌ {exc}")
        return 1


def cmd_make_owner(args: argparse.Namespace) -> int:
    """Make an existing login the owner: it sees everything, is never limited
    by a plan, and can open the Plans Manager."""
    return _run(apply_role, args.username, "owner", "make-owner command")


def cmd_set_role(args: argparse.Namespace) -> int:
    return _run(apply_role, args.username, args.role, args.reason)


def cmd_disable_user(args: argparse.Namespace) -> int:
    return _run(apply_disable, args.username, args.reason)


def cmd_unlock_user(args: argparse.Namespace) -> int:
    return _run(apply_unlock, args.username)


def cmd_revoke_sessions(args: argparse.Namespace) -> int:
    return _run(apply_revoke, args.username)


def _ensure_brain_enabled_in_env() -> None:
    """Turn the brain on in `.env` so local matches docker-compose / prod TradeMind."""
    import re

    from swing_trade_ml.core.config import REPO_ROOT

    env_path = REPO_ROOT / ".env"
    example = REPO_ROOT / ".env.example"
    if not env_path.exists():
        if not example.exists():
            raise SystemExit("No .env or .env.example at repo root")
        env_path.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
        print("Created .env from .env.example")
    text = env_path.read_text(encoding="utf-8")
    if re.search(r"^BRAIN_ENABLED\s*=", text, flags=re.MULTILINE | re.IGNORECASE):
        new = re.sub(
            r"^BRAIN_ENABLED\s*=.*",
            "BRAIN_ENABLED=true",
            text,
            flags=re.MULTILINE | re.IGNORECASE,
        )
    else:
        new = text.rstrip() + "\nBRAIN_ENABLED=true\n"
    env_path.write_text(new, encoding="utf-8")
    print("✅ BRAIN_ENABLED=true in .env")


def cmd_local_dev(args: argparse.Namespace) -> int:
    """Local only: enable TradeMind in `.env` and make every login an owner."""
    from sqlalchemy import select

    from swing_trade_ml.core.config import settings
    from swing_trade_ml.db.models.session import User
    from swing_trade_ml.db.session import session_scope

    if settings.ENVIRONMENT != "local":
        print("❌ local-dev only runs when ENVIRONMENT=local")
        return 1
    _ensure_brain_enabled_in_env()
    with session_scope() as db:
        users = list(db.execute(select(User)).scalars().all())
        if not users:
            print("No users yet — sign up once, then run: swingtrade local-dev")
            return 0
        promoted = [u.username for u in users if not u.is_superuser]
        for u in users:
            u.is_superuser = True
    if promoted:
        print(f"✅ Owner: {', '.join(promoted)}")
    else:
        print("✅ Owner account(s) already set")
    print("Restart the API, then open /trademind (or log in — owners land on TradeMind).")
    return 0


def cmd_kite_login(args: argparse.Namespace) -> int:
    """Run the unattended Kite login now, instead of waiting for the 06:10 cron.

    The scheduled job reports failures only over Telegram and only once a day,
    which makes a configuration mistake a 24-hour debugging loop. This runs the
    same code path on demand and prints the real error.
    """
    from swing_trade_ml.brokers.kite import kite_broker
    from swing_trade_ml.db.session import session_scope

    if args.check:
        diag = kite_broker.login_diagnostics()
        ok = diag.pop("ok", False)
        reason = diag.pop("reason", "")
        for key, value in diag.items():
            print(f"   {key:24} {value}")
        print()
        print(f"{'✅' if ok else '❌'} {reason}")
        return 0 if ok else 1

    with session_scope() as db:
        session = kite_broker.auto_login(db)

    print(f"✅ Auto-login succeeded — authenticated as {session.user_name or session.kite_user_id}")
    print(f"   Token valid until roughly {session.expires_at:%Y-%m-%d %H:%M} UTC")
    return 0


def cmd_sync_instruments(args: argparse.Namespace) -> int:
    from swing_trade_ml.brokers.kite import kite_broker
    from swing_trade_ml.core.config import settings
    from swing_trade_ml.db.session import session_scope
    from swing_trade_ml.services import ingestion

    with session_scope() as db:
        if not kite_broker.load_session(db):
            print("❌ No active Kite session. Log in at /api/v1/auth/kite/login first.")
            return 1
        count = ingestion.sync_instruments(db, args.exchange)
        matched = ingestion.set_watchlist(db, settings.watchlist, args.exchange)

    print(f"✅ Synced {count} instruments; watchlist set to {len(matched)} symbols")
    print(f"   {', '.join(matched)}")
    return 0


def cmd_sync_index(args: argparse.Namespace) -> int:
    from swing_trade_ml.brokers.kite import kite_broker
    from swing_trade_ml.core.config import settings
    from swing_trade_ml.db.session import session_scope
    from swing_trade_ml.services import ingestion

    with session_scope() as db:
        if not kite_broker.load_session(db):
            print("❌ No active Kite session. Log in at /api/v1/auth/kite/login first.")
            return 1
        try:
            count = ingestion.backfill_index(db, interval=args.interval, days=args.days)
        except ValueError as exc:
            print(f"❌ {exc}")
            return 1

    print(f"✅ Ingested {count:,} candles for {settings.BENCHMARK_INDEX_SYMBOL}")
    return 0


def cmd_sync_context_indices(args: argparse.Namespace) -> int:
    from swing_trade_ml.brokers.kite import kite_broker
    from swing_trade_ml.db.session import session_scope
    from swing_trade_ml.services import ingestion

    with session_scope() as db:
        if not kite_broker.load_session(db):
            print("❌ No active Kite session. Log in at /api/v1/auth/kite/login first.")
            return 1
        results = ingestion.backfill_context_indices(db, interval=args.interval, days=args.days)

    total = sum(results.values())
    print(f"✅ Ingested {total:,} candles across {len(results)} sector indices + INDIA VIX")
    for symbol, count in sorted(results.items()):
        print(f"   {symbol:<20} {count:>7,}")
    return 0


def cmd_backfill(args: argparse.Namespace) -> int:
    from swing_trade_ml.brokers.kite import kite_broker
    from swing_trade_ml.db.session import session_scope
    from swing_trade_ml.services import ingestion

    with session_scope() as db:
        if not kite_broker.load_session(db):
            print("❌ No active Kite session. Log in at /api/v1/auth/kite/login first.")
            return 1
        results = ingestion.backfill_watchlist(
            db, interval=args.interval, days=args.days, incremental=not args.full
        )

    total = sum(results.values())
    print(f"✅ Ingested {total:,} candles across {len(results)} symbols")
    for symbol, count in sorted(results.items()):
        print(f"   {symbol:<14} {count:>7,}")
    return 0


def cmd_train(args: argparse.Namespace) -> int:
    from swing_trade_ml.core.release_switches import promotion_refusal
    from swing_trade_ml.db.session import session_scope
    from swing_trade_ml.ml.train import train_model

    if args.activate:
        # #328: activation needs the owner's approval of the finished file, so it is never done here.
        print(f"❌ {promotion_refusal() or 'Activating straight after training is not allowed.'}")
        print("   Nothing was trained. Run again without --activate to train and save the model,")
        print("   review it, then make it active with `swingtrade promote`.")
        return 1

    with session_scope() as db:
        try:
            symbols = (
                [s.strip().upper() for s in args.symbols.split(",") if s.strip()] if args.symbols else None
            )
            if args.symbols_from_model:
                from sqlalchemy import select

                from swing_trade_ml.db.models.ml import MLModel

                src = db.execute(
                    select(MLModel)
                    .where(MLModel.name == args.symbols_from_model)
                    .order_by(MLModel.id.desc())
                    .limit(1)
                ).scalar_one_or_none()
                if src is None or not src.training_symbols:
                    raise ValueError(
                        f"No trained model named {args.symbols_from_model!r} to copy symbols from"
                    )
                symbols = list(src.training_symbols)
            model = train_model(
                db,
                name=args.name,
                symbols=symbols,
                algorithm=args.algorithm,
                interval=args.interval,
                horizon_days=args.horizon_days,
                target_return=args.target_return,
                stop_return=args.stop_return,
                auto_activate=args.activate,
                walk_forward_folds=args.walk_forward_folds,
                calibrate=args.calibrate,
                invoked_by="cli",
            )
        except ValueError as exc:
            print(f"❌ {exc}")
            return 1

        print(f"✅ Trained {model.name}:{model.version} ({model.algorithm})")
        print(f"   horizon/target   {model.prediction_horizon_days}d / +{model.target_return_pct:.1%}")
        print(f"   samples          {model.n_samples:,}")
        print(f"   accuracy         {model.accuracy:.4f}")
        print(f"   precision        {model.precision:.4f}")
        print(f"   recall           {model.recall:.4f}")
        print(f"   ROC AUC          {model.roc_auc:.4f}")
        print(
            f"   precision @ {model.metrics.get('threshold', 0):.2f}  "
            f"{model.metrics.get('precision_at_threshold', 0):.4f}"
        )
        print(f"   status           {model.status}")
        if not args.activate:
            print(f"\n   After review, make it active with: swingtrade promote {model.id} (owner approval)")

        top = list(model.feature_importance.items())[:10]
        if top:
            print("\n   Top features:")
            for name, value in top:
                print(f"     {name:<22} {value:.4f}")
    return 0


def _promotion_command(args: argparse.Namespace, action: str) -> int:
    """`swingtrade promote` / `rollback` (#328): spends an approval the signed-in owner recorded through
    POST /ml/approvals. No approver name is typed here; the approval carries who approved."""
    from swing_trade_ml.db.session import session_scope
    from swing_trade_ml.ml import promotion

    with session_scope() as db:
        fn = promotion.promote if action == "promote" else promotion.rollback
        try:
            model = fn(db, args.model_id, args.approval_id, invoked_by="cli")
        except ValueError as exc:
            print(f"❌ {exc}")
            print("   Nothing changed.")
            return 1
        print(f"✅ {model.name}:{model.version} is now active ({action}, approval {args.approval_id})")
    return 0


def cmd_promote(args: argparse.Namespace) -> int:
    return _promotion_command(args, "promote")


def cmd_rollback(args: argparse.Namespace) -> int:
    return _promotion_command(args, "rollback")


def cmd_scan(args: argparse.Namespace) -> int:
    # The day's scan itself (#316): one at a time, only once the session's prices are in,
    # and at most once per session. Exit code 1, with the reason, when it did not run.
    from swing_trade_ml.workers.jobs import run_manual_scan

    if args.interval != "day":
        print("❌ Only the daily scan can be started by hand")
        return 2
    scan = run_manual_scan()
    if scan.result is None:
        print(f"❌ Scan not run: {scan.message}")
        return 1
    result = scan.result

    print("✅ Scan complete")
    print(f"   strategies   {result.strategies_run}")
    print(f"   evaluated    {result.instruments_evaluated}")
    print(f"   signals      {result.signals_generated}  (buys {result.buys}, exits {result.exits})")
    print(f"   executed     {result.executed}")
    if result.errors:
        print(f"   errors       {len(result.errors)}")
        for err in result.errors[:10]:
            print(f"     • {err}")
    return 0


def cmd_backtest(args: argparse.Namespace) -> int:
    from datetime import date

    from swing_trade_ml.core.config import settings
    from swing_trade_ml.db.session import session_scope
    from swing_trade_ml.services.backtest import run_backtest
    from swing_trade_ml.services.research_validity import (
        HAND_PICKED,
        TODAYS_WATCHLIST,
        plain_lines,
        research_summary,
    )

    symbols = [s.strip().upper() for s in args.symbols.split(",")] if args.symbols else settings.watchlist
    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end) if args.end else date.today()

    with session_scope() as db:
        try:
            result = run_backtest(
                db,
                strategy_type=args.strategy,
                symbols=symbols,
                start=start,
                end=end,
                interval=args.interval,
            )
        except ValueError as exc:
            print(f"❌ {exc}")
            return 1
        research = research_summary(
            db,
            [date.fromisoformat(e["date"]) for e in result.equity_curve],
            stocks=HAND_PICKED if args.symbols else TODAYS_WATCHLIST,
        )

    stats = result.stats
    print(f"✅ Backtest complete — {args.strategy}, {len(symbols)} symbols, {start} to {end}")
    print(f"   starting capital   ₹{result.starting_capital:,.2f}")
    print(f"   ending value       ₹{result.ending_value:,.2f}")
    print(f"   total return       {stats['total_return_pct']:+.2%}")
    print(f"   trades             {stats['total_trades']}  (win rate {stats['win_rate']:.1%})")
    print(f"   profit factor      {stats['profit_factor']:.2f}")
    print(f"   expectancy/trade   ₹{stats['expectancy']:,.2f}")
    print(f"   max drawdown       {stats['max_drawdown_pct']:.2%}")
    print(f"   sharpe / sortino   {stats['sharpe_ratio']:.2f} / {stats['sortino_ratio']:.2f}")
    print(f"   total charges      ₹{stats['total_charges']:,.2f}")
    for line in plain_lines(research, whole=True):
        print(line)
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    from swing_trade_ml.brokers import get_broker
    from swing_trade_ml.core.config import settings
    from swing_trade_ml.db.session import check_connection, session_scope
    from swing_trade_ml.ml.registry import get_active_model
    from swing_trade_ml.services import portfolio

    print(f"App              {settings.APP_NAME}")
    print(f"Environment      {settings.ENVIRONMENT}")
    print(f"Trading mode     {get_broker().mode.upper()}")
    print(f"Live enabled     {settings.is_live_trading}")
    print(f"Database         {'reachable' if check_connection() else 'UNREACHABLE'}")
    print(f"Kite configured  {settings.kite_configured}")
    print(f"Telegram         {'enabled' if settings.TELEGRAM_ENABLED else 'disabled'}")

    if not check_connection():
        return 1

    with session_scope() as db:
        model = get_active_model(db)
        print(f"Active model     {f'{model.name}:{model.version}' if model else 'none'}")
        stats = portfolio.performance_stats(db)
        print()
        print(f"Portfolio value  ₹{stats['total_value']:,.2f}")
        print(f"Cash             ₹{stats['cash']:,.2f}")
        print(f"Total P&L        ₹{stats['total_pnl']:,.2f}  ({stats['total_return_pct']:+.2%})")
        print(f"Open positions   {stats['open_positions']}")
        print(f"Closed trades    {stats['total_trades']}  (win rate {stats['win_rate']:.1%})")
    return 0


def _grade_horizons(db, since) -> None:
    """#697 L3: grade the per-horizon records and print one line per horizon and model. Silent while
    BRAIN_MULTI_HORIZON is off; prints no results while the blind trial is sealed."""
    from datetime import UTC, datetime

    from swing_trade_ml.brain import horizon_outcomes
    from swing_trade_ml.services import trial_seal

    graded = horizon_outcomes.grade_if_enabled(db, datetime.now(UTC))
    if graded is None:
        return
    db.commit()
    print(f"Horizon records graded: {graded}")
    if trial_seal.SEALED:
        return
    report = horizon_outcomes.horizon_report(db, since)
    print(report["caveat"])
    for g in report["groups"]:
        print(
            f"  {g['horizon_days']}d {g['model_name']} {g['model_version']} ({g['state']}): "
            f"{g['n']} finished, target {g['hit_rate']:.0%}, average after costs {g['avg_net_return']:+.2%}"
        )
    # Unfinished practice trades, each in its own window (read only; nothing is stored or acted on).
    from swing_trade_ml.core.market_session import last_closed_trading_day

    open_ = horizon_outcomes.open_trades(db, last_closed_trading_day(datetime.now(UTC)))
    if open_:
        print("Unfinished practice trades, each in its own window:")
    for t in open_:
        print(f"  {t['symbol']} {t['horizon_days']}d ({t['policy_code']}): {t['reason']}")


def _print_learning_summary(report: dict, since, heading: str) -> None:
    scope = f" since {since.isoformat()}" if since else ""
    print(heading)
    print(f"Scored {report['newly_scored']} newly finished ideas ({report['n_scored']} in total){scope}.")
    if report["note"]:
        print(report["note"])
    if report["by_band"]:
        print("By confidence band:")
        for b in report["by_band"]:
            print(
                f"  {b['band']:<8} n={b['n']:<4} said {b['said']:.0%}  "
                f"hit {b['hit']:.0%}  avg {b['avg_r']:+.2f} R"
            )
    if report["by_word"]:
        print("By decision word:")
        for w in report["by_word"]:
            print(f"  {w['word']:<6} n={w['n']:<4} hit {w['hit']:.0%}  avg {w['avg_r']:+.2f} R")
    for line in report["failures"]:
        print(f"  ! {line}")
    for line in report["drift_lines"]:
        print(f"  ~ {line}")
    for p in report["new_proposals"]:
        print(f"  New proposal: {p['title']}")


def _print_run(db, run_id: str) -> None:
    from swing_trade_ml.brain import service
    from swing_trade_ml.db.models.brain import BrainRun

    run = db.get(BrainRun, run_id)
    print(f"Run {run.id}  ({run.kind}, {run.ms} ms, as of {run.as_of:%Y-%m-%d %H:%M})")
    print(f"Market: {run.banner_mode} — {run.banner_headline}")
    for d in service.decisions_for(db, run_id):
        print(f"  {d.symbol:<14} {d.word:<8} {d.reasons[0] if d.reasons else ''}")
    fallbacks = [e["step"] for e in run.trace if e["module_id"] == "fallback"]
    if fallbacks:
        print(f"Steps answered by their fallback: {', '.join(fallbacks)}")


def _learning_failed(command: str, exc: Exception) -> int:
    """A failed M09 learning run: error log, one alert on the existing notifier, exit 1."""
    from swing_trade_ml.notifications import notifier

    log.error("brain.learning_failed", command=command, error=str(exc))
    print(f"❌ brain {command} failed: {exc}", file=sys.stderr)
    body = f"<code>{str(exc)[:800]}</code>"
    notifier.send_sync(f"⚠️ <b>Job failed — brain {command}</b>\n\n{body}", "error")
    return 1


def _write_validation_report(db, args: argparse.Namespace, results, start, end) -> int:
    from pathlib import Path

    from swing_trade_ml.brain import validation
    from swing_trade_ml.core.config import REPO_ROOT
    from swing_trade_ml.services.brain_golive import compare

    report = validation.build_report(
        db,
        results,
        book=args.book,
        start=start,
        end=end,
        compare_snapshot=compare.report(db),
    )
    path = (
        Path(args.out)
        if args.out
        else validation.default_report_path(report, REPO_ROOT / "docs" / "brain" / "evidence")
    )
    validation.write_report(report, path)
    print()
    print(validation.plain_summary(report))
    print(f"Report written to {path}")
    return 0 if report.constitution_ok else 3


def _load_asof_model(db, name: str):
    """The newest registered model with this name, or None."""
    from sqlalchemy import select

    from swing_trade_ml.db.models.ml import MLModel

    stmt = select(MLModel).where(MLModel.name == name).order_by(MLModel.id.desc()).limit(1)
    return db.execute(stmt).scalar_one_or_none()


def cmd_brain(args: argparse.Namespace) -> int:
    if args.brain_command == "phase-b":
        # Offline research (evidence plan Phase B). Handled before any database session opens:
        # a dry run reads no data, and a real run is refused by its own guard until it is allowed.
        from swing_trade_ml.brain import phase_b

        return phase_b.cli(args)

    from datetime import UTC, date, datetime

    from swing_trade_ml.brain import service
    from swing_trade_ml.db.session import session_scope

    with session_scope() as db:
        if args.brain_command == "modules":
            for step in service.step_overview():
                mods = ", ".join(step["modules"]) or "— (fallback)"
                print(f"  {step['step']:<10} {mods}")
            for m in service.module_overview(db):
                lock = "  (mandatory)" if m["mandatory"] else ""
                print(f"  {m['id']}  {m['name']:<32} {m['mode']}{lock}")
            return 0
        if args.brain_command == "set":
            try:
                if args.module_id.upper() == "M06" and args.mode == "on":
                    # #328: M06 on serves the newest saved combiner; spend the owner's recorded approval
                    # (audited, committed together with the switch by set_mode).
                    from swing_trade_ml.ml import promotion

                    promotion.approve_m06_on(db, getattr(args, "approval_id", None), invoked_by="cli")
                service.set_mode(db, args.module_id, args.mode, by="cli")
            except (service.UnknownModuleError, service.ModeRefusedError, ValueError) as exc:
                # The approval's audit row was only flushed; session_scope commits on return, so undo it:
                # a refused switch must not burn the approval (#592).
                db.rollback()
                print(f"❌ {exc}", file=sys.stderr)
                return 1
            print(f"✅ {args.module_id.upper()} is now {args.mode}")
            return 0
        if args.brain_command == "run":
            from swing_trade_ml.brain import asof_guard

            try:
                # A date alone is the end of that IST day; a time is used as given. An intraday past time is
                # refused, not moved (D7).
                as_of = asof_guard.parse_cli_as_of(args.as_of)
            except asof_guard.IntradayPastAsOfError as exc:
                print(f"❌ {exc}", file=sys.stderr)
                return 1
            symbols = [s.strip().upper() for s in args.symbols.split(",")] if args.symbols else None
            from swing_trade_ml.brain import queue as brain_queue

            # Same single-flight lock as the worker: never overlap a run in progress.
            try:
                with brain_queue.run_lock(args.kind, args.book, wait_seconds=30):
                    _, run_id = service.run_brain(
                        db, kind=args.kind, as_of=as_of, symbols=symbols, book=args.book
                    )
            except brain_queue.RunBusyError as exc:
                print(f"⏳ {exc} Try again when it has finished.")
                return 1
            _print_run(db, run_id)
            return 0
        if args.brain_command == "meta-train":
            from swing_trade_ml.brain.modules.m06_reason import training
            from swing_trade_ml.ml import promotion

            try:
                promotion.refuse_combiner_save_while_m06_on(db)
            except promotion.PromotionError as exc:
                print(f"❌ {exc}", file=sys.stderr)
                return 1
            try:
                result = training.train_and_save(db, args.barrier_model, args.swing_model)
            except training.TrainingError as exc:
                print(f"❌ {exc}", file=sys.stderr)
                return 1
            r = result["report"]
            print(
                f"Saved {result['path'].name}: {r['n_rows']} unseen stock-days, {r['n_symbols']} stocks, "
                f"{r['window_start']} to {r['window_end']}, {r['folds']} monthly tests"
            )
            print(f"Base rate (reached +8% first): {r['base_rate']:.1%}")
            for name, m in r["candidates"].items():
                auc = f"{m['auc']:.3f}" if m["auc"] is not None else "n/a"
                top = f"{m['top_decile_hit_rate']:.1%}" if m["top_decile_hit_rate"] is not None else "n/a"
                print(f"  {name:<19} error (Brier) {m['brier']:.4f}  AUC {auc}  top-10% hit rate {top}")
            print(f"Chosen: {r['chosen']} — {r['why']}")
            return 0
        if args.brain_command == "memory-build":
            from swing_trade_ml.brain.modules.m05_memory import store
            from swing_trade_ml.brain.reader import DatedReader

            count = store.rebuild_from_reader(db, DatedReader(db, datetime.now(UTC), live=True))
            db.commit()
            print(
                f"Stored {count} past stock-days with what happened next (+8% before -4% in 15 trading days)."
            )
            return 0
        if args.brain_command == "episodes-backfill":
            from swing_trade_ml.brain.modules.m04_situations import store
            from swing_trade_ml.brain.reader import DatedReader

            count = store.sync_from_reader(db, DatedReader(db, datetime.now(UTC), live=True))
            db.commit()
            print(f"Stored {count} market episodes from the whole NIFTY history.")
            for e in store.market_episodes(db, limit=100):
                if e.label in ("correction", "bear phase", "crash"):
                    end = e.end_day.isoformat() if e.end_day else "still going"
                    change = (e.stats or {}).get("nifty_change")
                    print(
                        f"  {e.label:<11} {e.start_day} to {end}  NIFTY {change:+.1%}"
                        if change is not None
                        else f"  {e.label:<11} {e.start_day} to {end}"
                    )
            return 0
        if args.brain_command in ("learn", "rescore-learning"):
            from swing_trade_ml.brain.modules.m09_learn.learn import run_learning

            since = date.fromisoformat(args.since) if args.since else None
            try:
                report = run_learning(db, since=since)
                db.commit()
            except Exception as exc:  # noqa: BLE001
                # Watchdog: exit non-zero (see docs/brain/TESTING.md) and tell the owner once.
                db.rollback()
                return _learning_failed(args.brain_command, exc)
            title = (
                "M09 rescore-learning" if args.brain_command == "rescore-learning" else "M09 learning report"
            )
            from swing_trade_ml.services import trial_seal

            # The blind trial (services/trial_seal.py): print only ideas decided before it; count the rest.
            shown = trial_seal.learning_report(db, since)
            # A proposal made now was worked out from results that include the trial's: sealed while it runs.
            made_now = datetime.now(UTC)
            shown.update(
                newly_scored=report.get("newly_scored", 0),
                new_proposals=[
                    trial_seal.seal_proposal(p, made_now) for p in report.get("new_proposals", [])
                ],
            )
            _print_learning_summary(shown, since, title)
            _grade_horizons(db, since)
            return 0
        if args.brain_command in ("replay-week", "validate-week"):
            from swing_trade_ml.brain import queue as brain_queue
            from swing_trade_ml.brain.replay_week import (
                format_counts,
                resolve_replay_range,
                run_replay_week,
            )

            from_day = date.fromisoformat(args.from_date) if args.from_date else None
            to_day = date.fromisoformat(args.to_date) if args.to_date else None
            try:
                start, end = resolve_replay_range(from_day=from_day, to_day=to_day, days=args.days)
            except ValueError as exc:
                print(f"❌ {exc}", file=sys.stderr)
                return 1
            symbols = [s.strip().upper() for s in args.symbols.split(",")] if args.symbols else None
            print(f"Replay week {start.isoformat()} .. {end.isoformat()} ({args.book})")
            try:
                results = run_replay_week(
                    db,
                    start=start,
                    end=end,
                    book=args.book,
                    symbols=symbols,
                    wait_seconds=0,
                )
            except brain_queue.RunBusyError as exc:
                print(f"⏳ {exc} Try again when it has finished.")
                return 1
            from swing_trade_ml.services.research_validity import runs_validity

            verdicts = runs_validity(db, {row.run_id: row.day for row in results})
            for row in results:
                verdict = verdicts[row.run_id]
                note = "" if verdict.validated else f"  [diagnostic only: {verdict.reason}]"
                print(
                    f"  {row.day.isoformat()}  {row.run_id}  {row.banner}  "
                    f"{format_counts(row.counts)}  universe={row.universe_size}{note}"
                )
            print(f"Done — {len(results)} trading day(s) replayed.")
            if args.brain_command == "validate-week":
                return _write_validation_report(db, args, results, start, end)
            return 0
        if args.brain_command == "asof-train":
            from swing_trade_ml.ml.asof import train_asof_model

            symbols = [s.strip().upper() for s in args.symbols.split(",")] if args.symbols else None
            model = train_asof_model(db, date.fromisoformat(args.cutoff), symbols)
            print(
                f"✅ {model.name} {model.version}: {model.n_samples} rows, ROC AUC {model.roc_auc:.3f}. "
                "Research only: it is registered TRAINED and is never activated."
            )
            return 0
        if args.brain_command == "replay-score":
            import json
            from pathlib import Path

            from swing_trade_ml.brain import queue as brain_queue
            from swing_trade_ml.brain import replay_score
            from swing_trade_ml.brain.replay_report import plain_summary
            from swing_trade_ml.brain.replay_week import resolve_replay_range
            from swing_trade_ml.core.config import REPO_ROOT

            from_day = date.fromisoformat(args.from_date) if args.from_date else None
            to_day = date.fromisoformat(args.to_date) if args.to_date else None
            try:
                start, end = resolve_replay_range(from_day=from_day, to_day=to_day, days=args.days)
            except ValueError as exc:
                print(f"❌ {exc}", file=sys.stderr)
                return 1
            symbols = [s.strip().upper() for s in args.symbols.split(",")] if args.symbols else None
            asof_model = None
            if args.asof_model:
                asof_model = _load_asof_model(db, args.asof_model)
                if asof_model is None:
                    print(
                        f"❌ No model named {args.asof_model}. Make one with `brain asof-train --cutoff D`.",
                        file=sys.stderr,
                    )
                    return 1
            try:
                report = replay_score.run_replay_score(
                    db,
                    start=start,
                    end=end,
                    book=args.book,
                    symbols=symbols,
                    draws=args.draws,
                    asof_model=asof_model,
                    allow_in_sample=args.allow_in_sample,
                )
            except replay_score.ReplayWindowError as exc:
                print(f"❌ {exc}", file=sys.stderr)
                return 1
            except brain_queue.RunBusyError as exc:
                print(f"⏳ {exc} Try again when it has finished.")
                return 1
            path = (
                Path(args.out)
                if args.out
                else REPO_ROOT
                / "docs"
                / "brain"
                / "evidence"
                / f"replay_score_{start.isoformat()}_{end.isoformat()}.json"
            )
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
            print(plain_summary(report))
            print(f"Report written to {path}")
            return 0
        if args.brain_command == "strategy-create":
            from swing_trade_ml.services.brain_golive.shadow import ensure_brain_strategy

            s = ensure_brain_strategy(db)
            print(
                f"✅ Brain strategy '{s.name}' (id {s.id}) is active in practice mode: "
                "its ideas are recorded and scored, nothing is bought."
            )
            return 0
        if args.brain_command == "shadow-scan":
            from swing_trade_ml.services.brain_golive.shadow import run_brain_strategy

            result = run_brain_strategy(db)
            print(
                f"✅ Brain strategy scan: {result.signals_generated} signals "
                f"({result.buys} ideas to buy, nothing bought)"
            )
            for err in result.errors[:10]:
                print(f"   • {err}")
            return 0
        if args.brain_command == "split-check":
            from pathlib import Path

            from swing_trade_ml.core.config import REPO_ROOT
            from swing_trade_ml.services.split_check import format_report, run_split_contamination_check

            report = run_split_contamination_check(db, threshold=args.threshold)
            text = format_report(report)
            print(text)
            if args.save:
                out_dir = REPO_ROOT / "docs" / "brain" / "evidence"
                out_dir.mkdir(parents=True, exist_ok=True)
                stamp = report.generated_at.strftime("%Y%m%d")
                path = out_dir / f"split_check_{stamp}.md"
                path.write_text(text, encoding="utf-8")
                print(f"Saved summary to {path}")
            return 0
        if args.brain_command == "why":
            _, run_id = service.run_brain(db, kind="why", symbols=[args.symbol], book=args.book)
            _print_run(db, run_id)
            from swing_trade_ml.db.models.brain import BrainRun

            print("Trace:")
            for e in db.get(BrainRun, run_id).trace:
                print(f"  {e['step']:<10} {e['module_id']:<9} {e['status']:<9} {e['reason']}")
            return 0
    return 1


def cmd_backfill_watchlist_ids(args: argparse.Namespace) -> int:
    """Link personal watchlist rows that have no stock ID (#476). Idempotent; never overwrites."""
    from swing_trade_ml.db.session import session_scope
    from swing_trade_ml.services.watchlist_identity import backfill_watchlist_security_ids

    with session_scope() as db:
        counts = backfill_watchlist_security_ids(db)
    resolved, unresolved = counts["resolved"], counts["unresolved"]
    print(f"Watchlist stock IDs: {resolved} resolved, {unresolved} unresolved (left empty)")
    return 0


def cmd_eligibility(args: argparse.Namespace) -> int:
    """Which stocks the brain may consider for a new idea, and why the others may not (#770). Read-only."""
    from datetime import date, datetime
    from zoneinfo import ZoneInfo

    from swing_trade_ml.db.session import session_scope
    from swing_trade_ml.services.universe_eligibility import REASON_TEXT, universe_eligibility

    ist = ZoneInfo("Asia/Kolkata")
    if args.date:
        day = date.fromisoformat(args.date)
        as_of, live = datetime(day.year, day.month, day.day, 18, 30, tzinfo=ist), False  # after the day's bar
    else:
        as_of, live = datetime.now(ist), True
    with session_scope() as db:
        result = universe_eligibility(db, as_of, live=live)
    when = "now (live)" if live else f"{as_of:%d %b %Y} 18:30 IST (replay)"
    print(f"Eligibility {when}: {len(result.eligible)} eligible, {len(result.refused)} not eligible")
    for stock in result.refused:
        print(f"  {stock.symbol:<16} {'; '.join(REASON_TEXT[r] for r in stock.reasons)}")
        for detail in stock.details:
            print(f"  {'':<16}   {detail}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="swingtrade", description="Swing Trade ML operations")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db", help="Create or migrate the database schema").set_defaults(func=cmd_init_db)

    p = sub.add_parser("create-user", help="Create a dashboard login")
    p.add_argument("--username", required=True)
    p.add_argument("--password", required=True)
    p.add_argument("--email", default=None)
    p.add_argument("--role", required=True, choices=["owner", "tester", "member"])
    p.set_defaults(func=cmd_create_user)

    sub.add_parser("audit-roles", help="List every login and its role (changes nothing)").set_defaults(
        func=cmd_audit_roles
    )
    p = sub.add_parser("set-role", help="Change a login's role (audited; ends their sessions)")
    p.add_argument("--username", required=True)
    p.add_argument("--role", required=True, choices=["owner", "tester", "member"])
    p.add_argument("--reason", required=True)
    p.set_defaults(func=cmd_set_role)
    p = sub.add_parser("disable-user", help="Stop a login from signing in (audited)")
    p.add_argument("--username", required=True)
    p.add_argument("--reason", required=True)
    p.set_defaults(func=cmd_disable_user)
    p = sub.add_parser("unlock-user", help="Lift a sign-in pause early (audited)")
    p.add_argument("--username", required=True)
    p.set_defaults(func=cmd_unlock_user)
    p = sub.add_parser("revoke-sessions", help="End every session of a login (audited)")
    p.add_argument("--username", required=True)
    p.set_defaults(func=cmd_revoke_sessions)

    p = sub.add_parser("make-owner", help="Make an existing login the owner (sees everything, manages plans)")
    p.add_argument("username")
    p.set_defaults(func=cmd_make_owner)

    sub.add_parser(
        "local-dev",
        help="Local only: BRAIN_ENABLED=true in .env and every login becomes owner",
    ).set_defaults(func=cmd_local_dev)

    p = sub.add_parser("sync-instruments", help="Refresh the instrument master from Kite")
    p.add_argument("--exchange", default="NSE")
    p.set_defaults(func=cmd_sync_instruments)

    p = sub.add_parser(
        "kite-login",
        help="Run the unattended Kite login now (same path as the 06:10 job)",
    )
    p.add_argument(
        "--check",
        action="store_true",
        help="Diagnose only: verify config and ask Zerodha which 2FA types this "
        "account accepts, without submitting a TOTP code or completing a login",
    )
    p.set_defaults(func=cmd_kite_login)

    p = sub.add_parser("sync-index", help="Ingest the benchmark index (settings.BENCHMARK_INDEX_SYMBOL)")
    p.add_argument("--interval", default="day")
    p.add_argument("--days", type=int, default=None)
    p.set_defaults(func=cmd_sync_index)

    p = sub.add_parser(
        "sync-context-indices",
        help="Ingest every sector index + INDIA VIX the feature pipeline needs "
        "(ml.sector_map.CONTEXT_INDEX_SYMBOLS)",
    )
    p.add_argument("--interval", default="day")
    p.add_argument("--days", type=int, default=None)
    p.set_defaults(func=cmd_sync_context_indices)

    p = sub.add_parser("backfill", help="Download historical candles")
    p.add_argument("--interval", default="day")
    p.add_argument("--days", type=int, default=None)
    p.add_argument("--full", action="store_true", help="Re-fetch everything, not just the gap")
    p.set_defaults(func=cmd_backfill)

    p = sub.add_parser("eligibility", help="Which stocks the brain may consider today, and why not (read-only)")
    p.add_argument("--date", default=None, help="Replay this IST day (YYYY-MM-DD); default: live, now")
    p.set_defaults(func=cmd_eligibility)

    p = sub.add_parser("backfill-watchlist-ids", help="Link personal watchlist rows to their stock ID")
    p.set_defaults(func=cmd_backfill_watchlist_ids)

    p = sub.add_parser("train", help="Train a model")
    p.add_argument("--name", default="swing_classifier")
    p.add_argument(
        "--algorithm",
        default="lightgbm",
        choices=["lightgbm", "random_forest", "gradient_boosting", "logistic_regression"],
    )
    p.add_argument("--interval", default="day")
    p.add_argument(
        "--horizon-days",
        type=int,
        default=None,
        help="Prediction horizon in trading days (default: settings.ML_PREDICTION_HORIZON_DAYS)",
    )
    p.add_argument(
        "--target-return",
        type=float,
        default=None,
        help="Upper barrier — the gain that counts as a win, e.g. 0.08 for 8%% "
        "(default: settings.ML_TARGET_RETURN_PCT)",
    )
    p.add_argument(
        "--stop-return",
        type=float,
        default=None,
        help="Lower barrier — the fall that counts as a loss if touched FIRST, "
        "e.g. 0.04 for 4%% (default: settings.ML_STOP_RETURN_PCT)",
    )
    p.add_argument(
        "--walk-forward-folds",
        type=int,
        default=0,
        help="Also score on this many successive earlier windows and store them "
        "in the model's metrics (default: 0, off)",
    )
    p.add_argument(
        "--calibrate",
        action="store_true",
        help="Fit an isotonic map on a later slice so a stated 70%% confidence hits near 70%% (default: off)",
    )
    p.add_argument("--symbols", default=None, help="Comma-separated tradingsymbols (default: the watchlist)")
    p.add_argument(
        "--symbols-from-model",
        default=None,
        help="Train on the same stocks the newest model with this name was trained on "
        "(e.g. swing_classifier_midcap) - how the mid/small-cap tier lists are reproduced",
    )
    p.add_argument(
        "--activate", action="store_true", help="Refused (#328): train, review, then use `swingtrade promote`"
    )
    p.set_defaults(func=cmd_train)

    for verb, func, what in (
        ("promote", cmd_promote, "Make a trained model active with a recorded owner approval"),
        ("rollback", cmd_rollback, "Restore the model the last recorded promotion replaced"),
    ):
        p = sub.add_parser(verb, help=what)
        p.add_argument("model_id", type=int)
        p.add_argument(
            "--approval-id", type=int, required=True, help="Owner approval id (POST /ml/approvals)"
        )
        p.set_defaults(func=func)

    p = sub.add_parser("scan", help="Run all active strategies now")
    p.add_argument("--interval", default="day")
    p.set_defaults(func=cmd_scan)

    p = sub.add_parser("backtest", help="Replay a strategy against stored historical candles")
    p.add_argument("--strategy", required=True, choices=["ml_swing", "sma_crossover"], help="Strategy type")
    p.add_argument("--symbols", default=None, help="Comma-separated tradingsymbols (default: the watchlist)")
    p.add_argument("--start", required=True, help="YYYY-MM-DD")
    p.add_argument("--end", default=None, help="YYYY-MM-DD (default: today)")
    p.add_argument("--interval", default="day")
    p.set_defaults(func=cmd_backtest)

    sub.add_parser("status", help="Show system and portfolio status").set_defaults(func=cmd_status)

    p = sub.add_parser("brain", help="The TradeMind brain: modules, switches, runs, why")
    brain_sub = p.add_subparsers(dest="brain_command", required=True)
    brain_sub.add_parser("modules", help="List the eight steps and installed modules")
    b = brain_sub.add_parser("set", help="Switch a module on, to shadow, or off")
    b.add_argument("module_id")
    b.add_argument("mode", choices=["on", "shadow", "off"])
    b.add_argument("--approval-id", type=int, default=None, help="Owner approval id (needed for M06 on)")
    b = brain_sub.add_parser("run", help="Run the brain now (or replay a past date)")
    b.add_argument("--kind", default="nightly", choices=["nightly", "intraday", "why"])
    b.add_argument("--as-of", default=None, help="YYYY-MM-DD: replay that day (no live-only inputs)")
    b.add_argument("--symbols", default=None, help="Comma-separated (default: the watchlist)")
    b.add_argument("--book", default="paper", choices=["paper", "live"])
    b = brain_sub.add_parser("meta-train", help="Train and test M06's calibrated combiner on unseen months")
    b.add_argument("--barrier-model", default="swing_classifier_barrier")
    b.add_argument("--swing-model", default="swing_classifier")
    brain_sub.add_parser(
        "memory-build", help="Rebuild the memory of past stock-days and their outcomes (M05)"
    )
    brain_sub.add_parser("episodes-backfill", help="Label the whole NIFTY history into market episodes (M04)")
    b = brain_sub.add_parser("learn", help="Score finished ideas and show the weekly learning report (M09)")
    b.add_argument("--since", default=None, help="YYYY-MM-DD: only ideas decided on or after this day")
    b = brain_sub.add_parser(
        "rescore-learning",
        help="Rescore finished ideas and print the M09 learning summary (Phase 1 gate)",
    )
    b.add_argument("--since", default=None, help="YYYY-MM-DD: only ideas decided on or after this day")
    b = brain_sub.add_parser(
        "replay-week",
        help="Replay nightly brain runs for each IST trading day in a range (historical gate)",
    )
    b.add_argument("--from", dest="from_date", default=None, help="YYYY-MM-DD (inclusive)")
    b.add_argument("--to", dest="to_date", default=None, help="YYYY-MM-DD (inclusive)")
    b.add_argument(
        "--days",
        type=int,
        default=None,
        help="Replay this many trading days ending at the last fully closed day (alternative to --from/--to)",
    )
    b.add_argument("--symbols", default=None, help="Comma-separated (default: full universe)")
    b.add_argument("--book", default="paper", choices=["paper", "live"])
    b = brain_sub.add_parser(
        "validate-week",
        help="replay-week, then write a validation report (JSON) and a plain-English summary",
    )
    b.add_argument("--from", dest="from_date", default=None, help="YYYY-MM-DD (inclusive)")
    b.add_argument("--to", dest="to_date", default=None, help="YYYY-MM-DD (inclusive)")
    b.add_argument("--days", type=int, default=None, help="Trading days ending at the last closed day")
    b.add_argument("--symbols", default=None, help="Comma-separated (default: full universe)")
    b.add_argument("--book", default="paper", choices=["paper", "live"])
    b.add_argument(
        "--out", default=None, help="Report path (default: docs/brain/evidence/validation_week_*.json)"
    )
    b = brain_sub.add_parser(
        "replay-score",
        help="Replay past days, score every idea against what happened, compare with baselines (read-only)",
    )
    b.add_argument("--from", dest="from_date", default=None, help="YYYY-MM-DD (inclusive)")
    b.add_argument("--to", dest="to_date", default=None, help="YYYY-MM-DD (inclusive)")
    b.add_argument("--days", type=int, default=None, help="Trading days ending at the last closed day")
    b.add_argument("--symbols", default=None, help="Comma-separated (default: full universe)")
    b.add_argument("--book", default="paper", choices=["paper", "live"])
    b.add_argument("--draws", type=int, default=1_000, help="Random-baseline repeats")
    b.add_argument("--out", default=None, help="Report path (default: docs/brain/evidence/replay_score_*)")
    b.add_argument("--asof-model", default=None, help="Name of a model made by `brain asof-train`")
    b.add_argument(
        "--allow-in-sample",
        action="store_true",
        help="Allow days the model trained on (the report says IN-SAMPLE)",
    )
    b = brain_sub.add_parser(
        "asof-train", help="Train a research model on data known by a cutoff day (never activated)"
    )
    b.add_argument("--cutoff", required=True, help="YYYY-MM-DD: the last day whose outcome may be used")
    b.add_argument("--symbols", default=None, help="Comma-separated (default: the watchlist)")
    brain_sub.add_parser("strategy-create", help="Create the brain strategy in practice mode (M18)")
    brain_sub.add_parser("shadow-scan", help="Record today's brain ideas as strategy signals (M18)")
    b = brain_sub.add_parser(
        "split-check",
        help="Flag >30%% one-day moves on split/bonus ex-dates (B0 contamination check)",
    )
    b.add_argument(
        "--threshold", type=float, default=0.30, help="Absolute daily move fraction (default 0.30)"
    )
    b.add_argument(
        "--save",
        action="store_true",
        help="Write markdown summary under docs/brain/evidence/",
    )
    b = brain_sub.add_parser("why", help="Run the brain for one stock and show its full trace")
    b.add_argument("symbol")
    b.add_argument("--book", default="paper", choices=["paper", "live"])
    b = brain_sub.add_parser(
        "phase-b",
        help="Evidence plan Phase B: one run per candidate, refused before 9 Nov 2026 (--dry-run: plan)",
    )
    b.add_argument("--candidate", required=True, choices=["B1", "B2", "B3"])
    b.add_argument("--dry-run", action="store_true", help="print dates, stocks and manifest; score nothing")
    b.add_argument("--out", default=None, help="output folder (default docs/brain/evidence/phase_b)")
    p.set_defaults(func=cmd_brain)

    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # noqa: BLE001
        log.error("cli.failed", command=args.command, error=str(exc))
        print(f"❌ {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
