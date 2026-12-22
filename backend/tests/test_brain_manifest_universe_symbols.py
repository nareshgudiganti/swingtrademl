# ruff: noqa: E501 (plain-English text)
"""V2-M01-T07 slice S2 (owner-approved 22 Dec 2026): each brain run records the stock symbols it actually used in
its data manifest, so "what did run X look at" can be answered after the watchlist snapshot or a strategy list changes.

Format: `universe_symbols = {"count": n, "sha256": <hash of the sorted symbols>, "symbols": [..] | None}`. The list is
kept for up to UNIVERSE_SYMBOLS_CAP stocks; above that only the count and the hash are kept, so a manifest stays small.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime

from sqlalchemy import event

from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain import data_manifest as dm
from swing_trade_ml.brain.context import BrainContext

AS_OF = datetime(2026, 12, 16, 4, 0, tzinfo=UTC)


def _manifest(db, symbols, *, live=True):
    req = c.RunRequest(run_id="s2-run", kind="nightly", as_of=AS_OF, universe=tuple(symbols), live=live)
    return dm.build_data_manifest(db, req, BrainContext(request=req, reader=None))


def _sha(symbols):
    return hashlib.sha256("\n".join(sorted(symbols)).encode()).hexdigest()


def test_a_run_records_the_symbols_it_used_sorted(db_session):
    rec = _manifest(db_session, ["TCS", "ABC", "INFY"])["universe_symbols"]
    assert rec == {
        "count": 3,
        "sha256": _sha(["ABC", "INFY", "TCS"]),
        "symbols": ["ABC", "INFY", "TCS"],
        "truncated": False,
    }


def test_it_records_what_the_run_was_given_not_what_the_snapshot_holds(db_session):
    # an explicit symbol list (a run asked about two stocks) is recorded as it was, for a replay and a live run alike
    for live in (True, False):
        rec = _manifest(db_session, ["ZZZ", "AAA"], live=live)["universe_symbols"]
        assert rec["symbols"] == ["AAA", "ZZZ"] and rec["count"] == 2


def test_the_hash_ignores_order_and_changes_with_the_set(db_session):
    a = _manifest(db_session, ["B", "A"])["universe_symbols"]["sha256"]
    assert a == _manifest(db_session, ["A", "B"])["universe_symbols"]["sha256"]
    assert a != _manifest(db_session, ["A", "C"])["universe_symbols"]["sha256"]


def test_an_empty_universe_is_recorded_as_empty(db_session):
    rec = _manifest(db_session, [])["universe_symbols"]
    assert rec == {"count": 0, "sha256": _sha([]), "symbols": [], "truncated": False}


def test_the_list_is_capped_and_the_count_and_hash_survive(db_session):
    cap = dm.UNIVERSE_SYMBOLS_CAP
    exact = [f"S{i:04d}" for i in range(cap)]
    over = [*exact, "S9999"]
    assert _manifest(db_session, exact)["universe_symbols"]["symbols"] == exact
    big = _manifest(db_session, over)["universe_symbols"]
    assert big == {"count": cap + 1, "sha256": _sha(over), "symbols": None, "truncated": True}
    assert (
        _manifest(db_session, exact)["universe_symbols"]["truncated"] is False
    )  # exactly 500 is kept in full


def test_the_record_stays_small(db_session):
    cap = dm.UNIVERSE_SYMBOLS_CAP
    longest = [f"{'X' * 12}{i:03d}"[:15] for i in range(cap)]  # 15 characters is longer than any NSE symbol
    size = len(json.dumps(_manifest(db_session, longest)["universe_symbols"]))
    assert size <= 12_000  # about 11 KB worst case at the cap, whatever the universe is


def test_the_old_keys_stay_and_the_manifest_is_still_version_2(db_session):
    m = _manifest(db_session, ["A", "B"])
    assert m["manifest_version"] == 2  # an additive key: version 2 readers read it as before
    assert m["universe_count"] == 2
    for key in (
        "feature_set_version",
        "universe_snapshot_date",
        "connectors",
        "score_model",
        "policy",
        "bars",
    ):
        assert key in m
    json.dumps(m)  # still storable


def test_a_failure_is_none_and_the_rest_of_the_manifest_builds(db_session, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("no hash today")

    monkeypatch.setattr(dm.hashlib, "sha256", boom)
    m = _manifest(db_session, ["A"])
    assert m["universe_symbols"] is None and m["manifest_version"] == 2 and m["universe_count"] == 1


def test_it_adds_no_database_query(db_session):
    engine = db_session.get_bind()

    def count(symbols):
        n = []
        listener = lambda *a, **k: n.append(1)  # noqa: E731
        event.listen(engine, "before_cursor_execute", listener)
        try:
            _manifest(db_session, symbols)
        finally:
            event.remove(engine, "before_cursor_execute", listener)
        return len(n)

    assert count(["A"]) == count([f"S{i}" for i in range(50)])


def test_the_service_that_builds_the_manifest_is_not_changed():
    from pathlib import Path

    import swing_trade_ml.brain.service as service

    text = Path(service.__file__).read_text(encoding="utf-8")
    assert "build_data_manifest(db, req, ctx)" in text and "universe_symbols" not in text


# --- the fingerprint is deterministic: one canonical form -----------------------------------------------------
def test_the_canonical_form_is_stripped_upper_case_unique_and_sorted():
    assert dm.canonical_symbols(("b", " A ", "a", "", "  ", "B", "TCS")) == ["A", "B", "TCS"]
    assert (
        dm.universe_fingerprint(["A", "B"]) == hashlib.sha256(b"A" + bytes([10]) + b"B").hexdigest()
    )  # LF, no trailing one
    assert dm.universe_fingerprint([]) == hashlib.sha256(b"").hexdigest()


def test_any_order_duplicates_or_case_give_the_same_fingerprint_and_record(db_session):
    base = _manifest(db_session, ["INFY", "TCS", "ABC"])["universe_symbols"]
    for variant in (
        ["tcs", "abc", "infy"],
        ["TCS", "TCS", "ABC", "INFY", "abc"],
        [" ABC", "INFY ", "TCS"],
        ["INFY", "", "TCS", "ABC"],
    ):
        assert _manifest(db_session, variant)["universe_symbols"] == base


def test_the_fingerprint_changes_when_the_set_changes(db_session):
    base = _manifest(db_session, ["A", "B"])["universe_symbols"]["sha256"]
    assert _manifest(db_session, ["A", "B", "C"])["universe_symbols"]["sha256"] != base
    assert _manifest(db_session, ["A"])["universe_symbols"]["sha256"] != base
    assert dm.universe_fingerprint(["AB"]) != dm.universe_fingerprint(["A", "B"])  # the separator matters


# --- backward compatibility: older manifests, unknown keys ------------------------------------------------------------
def test_a_stored_manifest_without_the_key_is_read_as_before(db_session):
    from types import SimpleNamespace

    from swing_trade_ml.brain.score_evidence import run_model_identity

    old = {"manifest_version": 2, "universe_count": 3, "score_model": {"name": "m", "version": "1"}}
    new = {**old, "universe_symbols": {"count": 3, "sha256": "x", "symbols": ["A"], "truncated": False}}
    future = {**new, "some_future_key": {"anything": 1}}
    for manifest in (old, new, future):
        run = SimpleNamespace(id="r", context={"data_manifest": manifest})
        assert run_model_identity(db_session, run)["name"] == "m"  # readers ignore keys they do not know
    assert (old.get("universe_symbols") or {}).get("symbols") is None  # a reader of the new key must use .get
