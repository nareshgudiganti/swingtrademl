# ruff: noqa: E501 (long plain-English test text)
"""#356 TS9 and TS10 (TS11 is a frontend test: frontend/src/trademind/PageState.test.tsx). Fictional data only.

TS9   Restore the latest backup (R1 restore plan, #256): infra/deploy/restore-drill.sh runs for real under bash, with a
      stand-in `docker` that plays the live database and the throwaway restore container. The real restore runs on the
      droplet (owner-run); here the drill's own verdict is proved: the ledger and candle tables are compared, a table
      missing or emptied in the backup fails the drill, and a candles table that is not a hypertable fails it.
TS10  Telegram answers 500 to a safety-critical stop-loss alert: it is retried twice, then recorded as failed, shown on
      Admin (GET /admin/alert-health), and the bot token is never logged or shown.
Tests only. No app code, script or CI change.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest

from swing_trade_ml.core.config import settings
from swing_trade_ml.notifications import failure_log
from swing_trade_ml.notifications import telegram as tg
from swing_trade_ml.notifications.telegram import TelegramNotifier

REPO = Path(__file__).resolve().parents[2]
DRILL = REPO / "infra" / "deploy" / "restore-drill.sh"
BASH = shutil.which("bash")

# The tables the drill compares: the paper ledger (orders, trades, positions, equity snapshots) and the candles.
LEDGER_AND_CANDLES = ("candles", "positions", "trades", "orders", "portfolio_snapshots")

# ------------------------------------------------------------------ TS9: the restore drill's verdict

# Stand-in docker. Row counts come from $STUB_COUNTS (JSON: {"live": {table: n}, "drill": {table: n}}); a table
# absent from a side reads as missing. $STUB_HYPER is the hypertable count. Anything unexpected fails loudly.
DOCKER = r"""#!/usr/bin/env bash
case "$1" in
  inspect) echo "sha256:0123456789abcdef0123456789abcdef"; exit 0 ;;
  rm) exit 0 ;;
  run) exit 0 ;;
  logs) echo "PostgreSQL init process complete; ready for start up."; exit 0 ;;
  exec) ;;
  *) echo "stub docker: unexpected $*" >&2; exit 97 ;;
esac
shift
[ "$1" = "-i" ] && { cat >/dev/null; exit 0; }   # the restore replay reads the dump from stdin
container=$1
sql=""
for a in "$@"; do sql="$a"; done
case "$sql" in
  *"from pg_extension"*) echo "2.17.2"; exit 0 ;;
  "select 1") echo 1; exit 0 ;;
  *"timescaledb_information.hypertables"*) echo "${STUB_HYPER:-1}"; exit 0 ;;
  "select count(*) from "*)
    table=${sql#select count(*) from }
    side=live; [ "$container" = "stml-restore-drill" ] && side=drill
    python3 - "$side" "$table" <<'PY' 2>/dev/null || python - "$side" "$table" <<'PY2'
import json, os, sys
v = json.loads(os.environ["STUB_COUNTS"]).get(sys.argv[1], {}).get(sys.argv[2])
sys.exit(1) if v is None else print(v)
PY
import json, os, sys
v = json.loads(os.environ["STUB_COUNTS"]).get(sys.argv[1], {}).get(sys.argv[2])
sys.exit(1) if v is None else print(v)
PY2
    exit $? ;;
esac
exit 0   # in_drill setup commands (create database, pre/post restore)
"""

ALL_TABLES = [
    "instruments",
    "candles",
    "positions",
    "trades",
    "orders",
    "signals",
    "brain_runs",
    "brain_decisions",
    "ml_models",
    "users",
    "portfolio_snapshots",
]


def _run_drill(
    tmp_path: Path, *, live: dict, drill: dict, hyper: int = 1, counts: dict | None = None
) -> tuple[subprocess.CompletedProcess, str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "docker"
    stub.write_text(DOCKER, encoding="utf-8", newline="\n")
    stub.chmod(0o755)
    root = tmp_path / "backups"
    (root / "release-20261208_1600").mkdir(parents=True)
    # A fictional dump: a database switch line and one row of text is all the drill reads before the replay.
    (root / "release-20261208_1600" / "database.sql").write_text(
        "-- fictional dump\n\\connect swing_trade_ml\nSELECT 1;\n", encoding="utf-8", newline="\n"
    )
    if counts is not None:  # what daily-backup.sh records just before the dump
        (root / "release-20261208_1600" / "database.counts").write_text(
            "".join(f"{k} {v}\n" for k, v in counts.items()), encoding="utf-8", newline="\n"
        )
    # Only the test's own inputs: an inherited BACKUP_FILE (or container or DB name) would point the drill elsewhere.
    inherited = {k: v for k, v in os.environ.items() if k not in DRILL_INPUTS}
    env = {
        **inherited,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "BACKUP_ROOT": str(root),
        "STUB_COUNTS": json.dumps({"live": live, "drill": drill}),
        "STUB_HYPER": str(hyper),
        "UPGRADE_CHECK": "0",
    }
    done = subprocess.run([BASH, str(DRILL)], capture_output=True, text=True, env=env, timeout=120)
    record = root / "restore-drill-last.txt"
    return done, (record.read_text(encoding="utf-8") if record.is_file() else "")


def _same(n: int = 1000) -> dict:
    return dict.fromkeys(ALL_TABLES, n)


DRILL_INPUTS = frozenset(
    {
        "BACKUP_FILE",
        "BACKUP_ROOT",
        "LIVE_CONTAINER",
        "DB_USER",
        "DB_NAME",
        "UPGRADE_CHECK",
        "UPGRADE_REF",
        "API_CONTAINER",
        "APP_DIR",
    }
)

needs_bash = pytest.mark.skipif(BASH is None, reason="needs bash")


def test_ts9_the_drill_compares_the_ledger_and_candle_tables():
    text = DRILL.read_text(encoding="utf-8")
    tables_line = next(line for line in text.splitlines() if line.startswith("TABLES="))
    for table in LEDGER_AND_CANDLES:
        assert f" {table}" in tables_line or f'"{table}' in tables_line, table


@needs_bash
def test_ts9_a_backup_whose_totals_match_the_source_passes(tmp_path):
    done, record = _run_drill(tmp_path, live=_same(), drill=_same())
    assert done.returncode == 0, done.stdout + done.stderr
    assert "RESTORE DRILL PASSED" in done.stdout and record.startswith("passed ")
    for table in LEDGER_AND_CANDLES:
        assert any(line.split()[:4] == [table, "1000", "1000", "ok"] for line in done.stdout.splitlines()), (
            table
        )


@needs_bash
def test_ts9_an_unrelated_backup_file_in_the_shell_does_not_change_the_drill(tmp_path, monkeypatch):
    """restore-drill.sh gives BACKUP_FILE precedence over BACKUP_ROOT; the test must use its own fixture anyway."""
    monkeypatch.setenv("BACKUP_FILE", str(tmp_path / "somewhere-else" / "not-a-backup.sql.gz"))
    done, record = _run_drill(tmp_path, live=_same(), drill=_same())
    assert done.returncode == 0, done.stdout + done.stderr
    assert "RESTORE DRILL PASSED" in done.stdout and record.startswith("passed ")
    assert "not-a-backup" not in done.stdout + done.stderr


@needs_bash
@pytest.mark.parametrize("table", LEDGER_AND_CANDLES)
def test_ts9_a_ledger_or_candle_table_missing_from_the_backup_fails_the_drill(tmp_path, table):
    drill = {t: n for t, n in _same().items() if t != table}
    done, record = _run_drill(tmp_path, live=_same(), drill=drill)
    assert done.returncode == 1 and record.startswith("failed ")
    assert any(line.startswith(table) and "MISSING IN BACKUP" in line for line in done.stdout.splitlines()), (
        done.stdout
    )


@needs_bash
def test_ts9_an_emptied_candles_table_fails_the_drill(tmp_path):
    done, _ = _run_drill(tmp_path, live=_same(), drill={**_same(), "candles": 0})
    assert done.returncode == 1
    assert any(line.startswith("candles") and "EMPTY IN BACKUP" in line for line in done.stdout.splitlines())


@needs_bash
def test_ts9_candles_restored_as_a_plain_table_fails_the_drill(tmp_path):
    done, _ = _run_drill(tmp_path, live=_same(), drill=_same(), hyper=0)
    assert done.returncode == 1 and "candles is NOT a hypertable" in done.stdout


@needs_bash
def test_ts9_rows_deleted_since_the_backup_are_a_note_not_a_failure(tmp_path):
    done, _ = _run_drill(tmp_path, live={**_same(), "orders": 990}, drill=_same())
    assert done.returncode == 0
    assert any(
        line.startswith("orders") and "live has fewer rows" in line for line in done.stdout.splitlines()
    )


@needs_bash
def test_ts9_a_backup_holding_a_fraction_of_the_candles_fails_the_drill(tmp_path):
    done, _ = _run_drill(tmp_path, live={**_same(), "candles": 1_000_000}, drill={**_same(), "candles": 10})
    assert done.returncode == 1, done.stdout
    assert any(line.startswith("candles") and "SHORT" in line for line in done.stdout.splitlines()), (
        done.stdout
    )


@needs_bash
def test_ts9_with_counts_from_the_dump_a_single_missing_row_fails_the_drill(tmp_path):
    """Tolerance 0 against the counts taken before the dump, even when live has since grown."""
    done, _ = _run_drill(
        tmp_path, live={**_same(), "orders": 1500}, drill={**_same(), "orders": 999}, counts=_same()
    )
    assert done.returncode == 1, done.stdout
    assert any(
        line.startswith("orders") and "SHORT" in line and "1000" in line for line in done.stdout.splitlines()
    )


@needs_bash
def test_ts9_with_counts_from_the_dump_live_growth_since_the_backup_is_fine(tmp_path):
    done, _ = _run_drill(tmp_path, live={**_same(), "candles": 5000}, drill=_same(), counts=_same())
    assert done.returncode == 0, done.stdout
    assert "no shortfall allowed" in done.stdout


@needs_bash
def test_ts9_without_counts_a_small_gap_to_live_is_tolerated_but_a_big_one_is_not(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    ok, _ = _run_drill(tmp_path / "a", live={**_same(), "candles": 1000}, drill={**_same(), "candles": 950})
    assert ok.returncode == 0, ok.stdout
    bad, _ = _run_drill(tmp_path / "b", live={**_same(), "candles": 1000}, drill={**_same(), "candles": 850})
    assert bad.returncode == 1 and "more than 10% below" in bad.stdout


# ------------------------------------------------------------------ TS10: Telegram 500 on a stop-loss alert

TOKEN = "000000:FICTIONAL-TS10-TOKEN"


@pytest.fixture()
def telegram_answers_500(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "MODEL_ARTIFACT_DIR", str(tmp_path))
    calls: list[str] = []

    class Answers500:
        def __init__(self, *a, **k) -> None: ...

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None):
            calls.append(url)
            return httpx.Response(500, text="Internal Server Error")

    spawned: list = []
    monkeypatch.setattr(tg.httpx, "AsyncClient", Answers500)
    monkeypatch.setattr(tg, "_spawn", lambda make: spawned.append(make))

    async def no_wait(seconds):
        return None

    monkeypatch.setattr(tg, "_sleep", no_wait)
    monkeypatch.setattr(TelegramNotifier, "enabled", property(lambda self: True))
    n = TelegramNotifier()
    n._token, n._chat_id = TOKEN, "1"
    return n, calls, spawned


def test_ts10_a_stop_loss_alert_refused_with_500_is_retried_recorded_and_shown_in_admin(
    client, telegram_answers_500, caplog
):
    n, calls, spawned = telegram_answers_500
    with caplog.at_level(logging.DEBUG):
        assert (
            asyncio.run(n.send("Stop-loss reached for TSTEN (fictional): sold 10 at 96.00", "signal"))
            is False
        )
        assert len(spawned) == 1
        asyncio.run(spawned[0]())
    assert len(calls) == 3  # the first try and two retries

    (entry,) = failure_log.needing_attention()
    assert entry["state"] == failure_log.GAVE_UP and entry["status"] == 500 and entry["attempts"] == 3

    r = client.get("/api/v1/admin/alert-health", headers={"X-API-Key": "test-api-key"})
    assert r.status_code == 200
    body = r.json()
    (row,) = body["needs_attention"]
    assert (row["state"], row["event"], row["status"], row["attempts"]) == (
        failure_log.GAVE_UP,
        "signal",
        500,
        3,
    )

    shown = r.text + json.dumps(failure_log.recent()) + caplog.text
    assert TOKEN not in shown and "FICTIONAL-TS10" not in shown
    assert "TSTEN" not in r.text  # the message text stays on the server too
