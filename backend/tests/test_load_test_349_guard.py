"""#349: the load-test script must refuse anything that is not a local dev server."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[1] / "scripts" / "load_test_349.py"
_spec = importlib.util.spec_from_file_location("load_test_349", _PATH)
tool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tool)


@pytest.mark.parametrize(
    "url",
    [
        "https://swingtrademl.com",
        "http://swingtrademl.com:8013",
        "http://203.0.113.5:8013",
        "http://localhost.evil.example:8013",
        "http://127.0.0.1.evil.example:8013",
        "https://127.0.0.1:8013",
        "http://127.0.0.1:8000",  # the owner's everyday dev stack
        "http://localhost:5173",
        "ftp://localhost:8013",
        "",
    ],
)
def test_non_local_or_owner_dev_urls_are_refused(url):
    with pytest.raises(SystemExit):
        tool.assert_local_url(url)


@pytest.mark.parametrize("url", ["http://127.0.0.1:8013", "http://localhost:8013", "http://[::1]:8013"])
def test_local_dev_urls_are_accepted(url):
    assert tool.assert_local_url(url).startswith("http://")


def test_the_database_is_the_scratch_test_database():
    assert tool.DB_URL.endswith("/swing_trade_ml_dev349_test")
    assert "@127.0.0.1:" in tool.DB_URL


def test_the_percentile_helper():
    assert tool.pct([], 0.5) != tool.pct([], 0.5)  # nan
    assert tool.pct(list(range(101)), 0.95) == 95
    assert tool.pct([5.0], 0.99) == 5.0


def test_the_http_client_ignores_proxy_settings_so_the_test_token_stays_on_localhost(monkeypatch):
    """The script sends a synthetic bearer token; a proxy from the environment must never carry it."""
    import httpx

    for var in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(var, "http://203.0.113.9:3128")
    for var in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(var, "")
    # Sanity: a default client really would route through that proxy.
    assert httpx.AsyncClient(base_url="http://127.0.0.1:8013")._mounts

    client = tool.make_client("http://127.0.0.1:8013", users=5)
    assert client._mounts == {}, "a proxy mount was picked up from the environment"
    assert client._trust_env is False


@pytest.mark.parametrize(
    "name", ["swing_trade_ml", "swing_trade_ml_test_x", "postgres", "swing_trade_ml_a_test?host=x", "x_test"]
)
def test_only_a_scratch_database_name_is_accepted(name):
    with pytest.raises(SystemExit):
        tool.scratch_db_name(name)


def test_a_fresh_scratch_database_can_be_named():
    assert tool.scratch_db_name("swing_trade_ml_tm083load_test") == "swing_trade_ml_tm083load_test"
    assert tool.scratch_db_name(None) == tool.scratch_db_name("") == "swing_trade_ml_dev349_test"


def test_the_leak_check_flags_only_someone_elses_marker():
    own, other = tool.marker_of(12), tool.marker_of(13)
    stats = tool.Stats()
    stats.check_isolation("a", own, "/me/watchlist", f'{{"buy_price": {own}.0, "volume": 17000012}}')
    assert (stats.own_seen, stats.leaks) == (1, [])
    stats.check_isolation("a", own, "/me/watchlist", f'{{"buy_price": {other}.0}}')
    assert stats.own_seen == 1 and len(stats.leaks) == 1 and str(other) in stats.leaks[0]


def test_the_client_lets_go_of_a_silent_connection_before_the_server_does():
    """PERF-07: with both limits at 5 s, a request sent just as the server hung up counted as dropped."""
    import inspect

    import uvicorn

    server_limit = inspect.signature(uvicorn.Config).parameters["timeout_keep_alive"].default
    client = tool.make_client("http://127.0.0.1:8013", users=5)
    assert client._transport._pool._keepalive_expiry <= server_limit / 2
