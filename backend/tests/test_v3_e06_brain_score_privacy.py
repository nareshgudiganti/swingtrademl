# ruff: noqa: E501 (plain-English test text)
"""V3-E-06 pull request 0: the Brain's scores reach the owner only, never any other account.

Every place that can hold a Brain score is filled with a number that appears nowhere else. Every GET route of the
app is then read as Free, Plus, Pro and Tester, with the plans switch on and off, and no answer may carry one of
those numbers: not as a value, not as a percentage, not inside a sentence, not as a place in the day's ranking.
The owner reads the same world and still gets them, so an empty answer cannot pass for a private one.
Fictional stocks only.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from identity_fixtures import instrument
from swing_trade_ml.api.v1.endpoints import signals as signals_api
from swing_trade_ml.brain import score_wording
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.enums import PositionStatus
from swing_trade_ml.core.market_session import last_closed_trading_day, previous_trading_day
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.brain import BrainDailyCheck, BrainDecision, BrainRun, BrainWeeklyHealth
from swing_trade_ml.db.models.session import User
from swing_trade_ml.db.models.trading import Order, Position, PositionScore, Signal, Strategy, Trade
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem
from swing_trade_ml.main import app
from swing_trade_ml.services import brain_score_privacy, public_verdict, trial_seal
from swing_trade_ml.services.brain_daily_check import CONSISTENCY_CHECK
from swing_trade_ml.services.brain_observatory.db import get_readonly_db
from swing_trade_ml.services.identity import ledger, writer
from swing_trade_ml.services.plans import set_plans_enabled
from test_permissions_review import _routes

IST = ZoneInfo("Asia/Kolkata")
API = "/api/v1"
API_KEY = {"X-API-Key": "test-api-key"}

IDEA, IDEA_BEFORE, HELD = 0.7391, 0.6287, 0.5873
AT_ENTRY, AT_LAST, TRAIL = 0.8123, 0.8127, 0.4519
CLOSED, SIGNAL, BUY_LEVEL = 0.9137, 0.6871, 0.8317
SECRETS = (IDEA, IDEA_BEFORE, HELD, AT_ENTRY, AT_LAST, TRAIL, CLOSED, SIGNAL, BUY_LEVEL)
PAUSE_REASON = "family reasons"
RANK_KEYS = {"rank", "rank_shared", "model_rank", "score_kind", "honest_score", "buy_level"}

ROLES = [
    ("member", "free", True),
    ("member", "free", False),
    ("member", "plus", True),
    ("member", "plus", False),
    ("member", "pro", True),
    ("member", "pro", False),
    ("tester", "free", True),
    ("tester", "free", False),
]


@pytest.fixture(autouse=True)
def _brain_on(monkeypatch, db_session):
    # Some routes read through a second, read-only connection: it must see this test's rows, or they answer empty.
    app.dependency_overrides[get_readonly_db] = lambda: db_session
    monkeypatch.setattr(trial_seal, "SEALED", False)
    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)
    yield
    app.dependency_overrides.pop(get_readonly_db, None)


def _login(db, name, role, plan="free"):
    user = User(username=name, hashed_password="x", is_active=True, role=role, plan=plan)
    db.add(user)
    db.flush()
    token = create_access_token(user.username, {"uid": user.id, "tv": 0})
    return user, {"Authorization": f"Bearer {token}"}


def _strategy(db, name, kind):
    s = Strategy(name=name, strategy_type=kind, mode="paper", is_active=True, params={}, execution_mode="advisory", owner_private=False)
    db.add(s)
    db.flush()
    return s


def _run(db, run_id, day: date | None, kind="nightly"):
    as_of = datetime.combine(day, time(15, 35), tzinfo=IST) if day else datetime.now(UTC)
    run = BrainRun(id=run_id, kind=kind, book="paper", live=True, status="done", as_of=as_of, started_at=as_of, finished_at=as_of, banner_mode="NORMAL")
    db.add(run)
    db.flush()
    return run


def _decide(db, run, symbol, score, *, kind="idea", word="WATCH", reasons=None):
    d = BrainDecision(
        run_id=run.id, symbol=symbol, kind=kind, word=word, confidence=score, score_source="model",
        model_version="v3e06", horizon_days=15, prediction_horizon_days=5, entry_low=100.0, entry_high=101.0,
        target=108.0, stop=96.0, qty=3,
        reasons=reasons or [
            score_wording.below_buy_level(score, BUY_LEVEL),
            f"The signals are weak or disagree (confidence {score:.2f}).",
            "In an up-trend.",
        ],
        evidence_text=f"The model scores this stock {score * 100:.0f} out of 100 against a buy level of {BUY_LEVEL * 100:.0f}. Buy near 100.",
    )  # fmt: skip
    db.add(d)
    db.flush()
    return d


def _signal(db, strategy, inst, decision, kind="BUY"):
    db.add(
        Signal(
            strategy_id=strategy.id, instrument_id=inst.id, signal_type=kind, mode="paper", price=100.0,
            confidence=SIGNAL, stop_loss=96.0, take_profit=108.0, horizon_days=15,
            reason=f"The model scores this stock {SIGNAL * 100:.0f} out of 100 against a buy level of {BUY_LEVEL * 100:.0f}.",
            features={"brain_decision_id": decision.id, "brain_word": "TRADE", "probability": SIGNAL},
            generated_at=datetime.now(UTC) - timedelta(hours=1),
        )
    )  # fmt: skip
    db.flush()


class World:
    pass


@pytest.fixture()
def world(db_session):
    db = db_session
    w = World()
    today = last_closed_trading_day(datetime.now(UTC))
    before = previous_trading_day(today)
    w.day = before
    w.inst = {s: instrument(db, s) for s in ("PVIDEA", "PVOTHER", "PVHELD", "PVSOLD")}
    w.sid = writer.ensure_for_instrument(db, w.inst["PVIDEA"])
    writer.ensure_for_instrument(db, w.inst["PVHELD"])
    w.brain = _strategy(db, "pv_brain", "brain")

    old, new = _run(db, "pv-before", before), _run(db, "pv-now", today)
    _decide(db, old, "PVIDEA", IDEA_BEFORE)
    _decide(db, old, "PVHELD", HELD, word="TRADE")
    w.idea = _decide(db, new, "PVIDEA", IDEA)
    _decide(db, new, "PVOTHER", IDEA_BEFORE, word="WAIT")
    _decide(db, new, "PVHELD", HELD, kind="holding", word="HOLD")
    _decide(db, _run(db, "pv-why", None, "why"), "PVIDEA", IDEA)
    for run in (old, new):
        ledger.append_from_brain_run(db, run.id)

    entry_at = datetime.combine(today, time(9, 30), tzinfo=IST)
    held = Position(
        strategy_id=w.brain.id, instrument_id=w.inst["PVHELD"].id, mode="paper", quantity=10, entry_price=100.0,
        current_price=101.0, stop_loss=96.0, take_profit=108.0, entry_at=entry_at, status=PositionStatus.OPEN,
        entry_confidence=AT_ENTRY, last_confidence=AT_LAST,
    )  # fmt: skip
    sold = Position(
        strategy_id=w.brain.id, instrument_id=w.inst["PVSOLD"].id, mode="paper", quantity=0, entry_price=100.0,
        entry_at=entry_at, status=PositionStatus.CLOSED, exit_at=datetime.now(UTC), exit_price=104.0,
        entry_confidence=CLOSED, last_confidence=CLOSED,
    )  # fmt: skip
    db.add_all([held, sold])
    db.flush()
    w.held = held
    db.add(PositionScore(position_id=held.id, as_of=today, score=TRAIL, band="easing", model_version="brain:model"))
    db.add(
        Trade(
            position_id=sold.id, strategy_id=w.brain.id, instrument_id=w.inst["PVSOLD"].id, symbol="PVSOLD",
            mode="paper", quantity=10, entry_price=100.0, exit_price=104.0, entry_at=entry_at,
            exit_at=datetime.now(UTC), holding_days=1, gross_pnl=40.0, charges=2.0, net_pnl=38.0, return_pct=0.04,
            exit_reason="TAKE_PROFIT", is_win=True,
        )
    )  # fmt: skip
    _signal(db, w.brain, w.inst["PVIDEA"], w.idea)
    _finished_and_failed(db, w, new, today)
    db.commit()
    return w


def _finished_and_failed(db, w, night, today):
    """What the first sweep did not have: a finished Brain signal (averages over one row), a failed run whose
    database error quotes the values it was saving, dropped modules, saved checks, and stored health checks."""
    _signal(db, w.brain, w.inst["PVSOLD"], w.idea)
    done = db.query(Signal).filter_by(instrument_id=w.inst["PVSOLD"].id).one()
    done.confidence, done.outcome, done.outcome_pct, done.outcome_at = CLOSED, "TARGET_HIT", 0.04, datetime.now(UTC)
    w.failed = _run(db, "pv-failed", None, "intraday")
    w.failed.status = "failed"
    pause = db.get(BrainRun, "pv-why")
    pause.banner_mode, pause.banner_headline = "NO_NEW_TRADES", f"{public_verdict.OWNER_PAUSE_MARK}: {PAUSE_REASON}"
    w.failed.started_at = pause.started_at + timedelta(microseconds=1)  # the newest, and still the same day
    w.failed.error = f"IntegrityError: INSERT INTO brain_decisions [parameters: {{'symbol': 'PVIDEA', 'confidence': {IDEA}}}]"
    dropped = f"bad output: PVIDEA confidence {IDEA} is not allowed"
    night.trace = [{"module_id": "M12", "status": "fallback", "reason": dropped, "step": "x"}]
    night.modules = {"M12": "on"}
    for d in db.query(BrainDecision).filter_by(run_id=night.id):
        d.checks = [
            {"check": "model_opinion", "state": "BLOCK", "required": True},
            {"check": "data_quality", "state": "PASS", "required": True},
        ]
    checks = [
        {"name": "Modules ran", "ok": False, "level": "fail", "detail": f"Dropped: M12 (on): {dropped}."},
        {"name": CONSISTENCY_CHECK, "ok": False, "level": "warn", "detail": f"Scores disagree. PVIDEA 5D: ledger {IDEA} but the score line shows {IDEA_BEFORE}."},
    ]
    run = {"run_id": night.id, "modules_dropped": [{"module": "M12", "mode": "on", "reason": dropped}], "check_counts": {"model_opinion": {"PASS": 1, "BLOCK": 2}, "data_quality": {"PASS": 3}}}
    db.add(BrainDailyCheck(day=today, status="check", checks=checks, run=run, intraday={"dropped": [{"module": "M12", "reason": dropped, "runs": 1}]}))
    db.add(BrainWeeklyHealth(status="fail", checks=checks[:1]))


def _save_idea(db, user, w):
    """A person's own saved copy of the Brain's idea (the link the app stores when an idea is saved)."""
    db.add(
        UserWatchlistItem(
            user_id=user.id, symbol="PVIDEA", added_at=datetime.now(UTC), source="manual",
            rec_brain_decision_id=w.idea.id,
        )
    )  # fmt: skip
    db.commit()


_STAMP = re.compile(r"\d{4}-\d{2}-\d{2}(T[\d:.]+(Z|[+-]\d{2}:\d{2})?)?")
_WORDS = re.compile(
    "|".join(rf"(?<![\d.]){re.escape(t)}(?!\d)" for s in SECRETS for t in (f"{s}", f"{s:.2f}", f"{s * 100:.0f}", f"{s * 100:.1f}"))
)


def _leaks(value, path="") -> list[str]:
    """Where a planted score, or a place in the ranking it gives, appears in an answer."""
    if path.endswith(".server_disk"):
        return []  # this computer's own disk figures
    if isinstance(value, dict):
        out = []
        for k, v in value.items():
            if k in RANK_KEYS and v not in (None, {}, []) and v != {"value": None, "source": None}:
                out.append(f"{path}.{k}={v}")
            out += _leaks(v, f"{path}.{k}")
        return out
    if isinstance(value, list):
        return [x for i, v in enumerate(value) for x in _leaks(v, f"{path}[{i}]")]
    if isinstance(value, bool) or value is None:
        return []
    if isinstance(value, (int, float)):
        hit = any(abs(value - s) < 6e-5 or abs(value - s * 100) < 6e-3 for s in SECRETS)
        whole = any(value == round(s * 100) for s in SECRETS) and re.search(r"score|confid|chance|points|value|said", path)
        return [f"{path}={value}"] if hit or whole else []
    found = _WORDS.search(_STAMP.sub("", str(value)))
    return [f"{path}={value!r}"] if found else []


def _reads(w) -> list[str]:
    """Every GET route of the app, filled in with this world's ids, plus the views the plan gate looks at."""
    fill = {
        "symbol": "PVIDEA", "run_id": "pv-now", "security_id": str(w.sid), "strategy_id": str(w.brain.id),
        "decision_id": str(w.idea.id), "position_id": str(w.held.id),
    }  # fmt: skip
    urls = [
        re.sub(r"\{([^}:]+)[^}]*\}", lambda m: fill.get(m[1], "1"), path)
        for method, path in _routes()
        if method == "GET" and "backup" not in path
    ]
    return [
        *urls,
        "/portfolio/positions/detailed?book=bot",
        "/portfolio/positions/detailed?book=tester",
        "/portfolio/trades?book=bot&all_time=true",
        "/portfolio/trades?book=tester&all_time=true",
        "/portfolio/paper-report?book=bot",
        "/portfolio/paper-report.csv?book=bot",
        "/portfolio/summary?book=bot",
        "/brain/runs/pv-before",
        "/brain/runs/latest?kind=nightly",
        f"/brain/why/PVIDEA?on={w.day.isoformat()}",
        "/brain/score-trail/PVHELD",
        "/brain/track/PVHELD",
        "/brain/changes?run_id=pv-now",
        "/signals?days=60",
        "/signals/latest?symbol=PVIDEA",
        "/signals/top-picks?min_confidence=0.5",
        "/beginner/stock/PVHELD",
        "/brain/runs/pv-failed",
        f"/ml/calibration?strategy_id={w.brain.id}",
        f"/ml/calibration?strategy_id={w.brain.id}&since={w.day.isoformat()}T00:00:00Z",
        "/ml/calibration?source=predictions",
        "/compare?symbols=PVIDEA,PVHELD",
        "/me/watchlist/search?q=PV",
        "/ml/predictions/accuracy/horizon?horizon_days=5",
        "/market-data/ltp?symbols=PVIDEA",
    ]


def _body(r):
    try:
        return r.json()
    except ValueError:
        return r.text


def test_the_owner_still_gets_every_brain_score(client, db_session, world):
    """The control: the same world does carry the numbers, and the owner's answers are unchanged."""
    user, owner = _login(db_session, "pv-owner", "owner")
    _save_idea(db_session, user, world)
    for url in (
        "/portfolio/positions/detailed?book=bot",
        "/portfolio/trades?book=bot&all_time=true",
        "/brain/runs/latest?kind=nightly",
        "/brain/runs/pv-now",
        "/brain/why/PVIDEA",
        f"/brain/why/PVIDEA?on={world.day.isoformat()}",
        "/brain/changes",
        "/brain/score-trail/PVIDEA",
        "/brain/shadow-test",
        "/signals",
        "/signals/latest?symbol=PVIDEA",
        "/signals/track-record",
        f"/strategies/{world.brain.id}/signals",
        "/me/watchlist/outcomes",
        "/ml/calibration",
        "/brain/health",
        "/brain/runs/pv-failed",
        "/brain/daily-checks/latest",
        "/brain/weekly-health",
        "/beginner/stock/PVIDEA",
        "/ops/digest",
    ):
        r = client.get(API + url, headers=owner)
        assert r.status_code == 200, (url, r.status_code, r.text[:200])
        assert _leaks(r.json()), f"{url}: the planted score is not there, so the privacy test would prove nothing"


@pytest.mark.parametrize(("role", "plan", "plans_on"), ROLES)
def test_no_other_account_gets_a_brain_score_from_any_route(client, db_session, world, role, plan, plans_on):
    user, headers = _login(db_session, f"pv-{role}-{plan}-{plans_on}", role, plan)
    _save_idea(db_session, user, world)
    set_plans_enabled(db_session, plans_on)
    screen = client.post(f"{API}/me/screens", headers=headers, json={"name": "Watch", "spec": {"word": "WATCH", "horizon": "15d"}})
    urls = _reads(world)
    if screen.status_code in (200, 201):
        urls.append(f"/me/screens/{screen.json()['id']}/digest")
    found, answered = {}, 0
    for url in urls:
        r = client.get(API + url, headers=headers)
        if r.status_code != 200:
            continue
        answered += 1
        if leaks := _leaks(_body(r)):
            found[url] = leaks[:4]
    assert answered >= 6
    assert not found, "\n".join(f"{u}: {x}" for u, x in found.items())


# ── the parts a sweep cannot see: order, search by threshold, copied text ─────────────────────────────────────


@pytest.mark.parametrize("path", ["/signals/picks", "/signals/buy-list"])
def test_the_place_in_a_list_says_nothing_about_the_brain_score(client, db_session, world, path, monkeypatch):
    """These lists are sorted by score. For a tester the Brain's rows come last, by symbol, without a score.
    Brain rows reach these lists only once an idea is a validated recommendation, so that check is answered yes."""
    monkeypatch.setattr(signals_api, "_brain_not_actionable", lambda *a: False)
    _signal(db_session, world.brain, world.inst["PVOTHER"], world.idea)
    row = db_session.query(Signal).filter_by(instrument_id=world.inst["PVOTHER"].id).one()
    first = db_session.query(Signal).filter_by(instrument_id=world.inst["PVIDEA"].id).one()
    first.confidence, row.confidence = 0.4021, SIGNAL
    db_session.query(Signal).filter_by(instrument_id=world.inst["PVSOLD"].id).delete()  # the finished one
    plain = _strategy(db_session, "pv_plain", "ml_swing")
    db_session.add(
        Signal(
            strategy_id=plain.id, instrument_id=world.inst["PVSOLD"].id, signal_type="BUY", mode="paper", price=100.0,
            confidence=0.2, stop_loss=96.0, take_profit=108.0, reason="plain", features={},
            generated_at=datetime.now(UTC) - timedelta(hours=1),
        )
    )  # fmt: skip
    db_session.commit()
    _, owner = _login(db_session, "pv-list-owner", "owner")
    _, tester = _login(db_session, "pv-list-tester", "tester")
    set_plans_enabled(db_session, False)
    mine = client.get(API + path, headers=owner).json()
    theirs = client.get(API + path, headers=tester).json()
    assert [r["symbol"] for r in mine][:2] == ["PVOTHER", "PVIDEA"], mine
    assert [r["symbol"] for r in theirs] == ["PVSOLD", "PVIDEA", "PVOTHER"], theirs
    assert [r["confidence"] for r in theirs] == [0.2, None, None]


def test_the_brain_score_cannot_be_found_by_trying_thresholds(client, db_session, world, monkeypatch):
    monkeypatch.setattr(signals_api, "_brain_not_actionable", lambda *a: False)
    _, owner = _login(db_session, "pv-top-owner", "owner")
    _, tester = _login(db_session, "pv-top-tester", "tester")
    set_plans_enabled(db_session, False)
    url = f"{API}/signals/top-picks?min_confidence="
    assert "PVIDEA" in client.get(url + "0.68", headers=owner).text
    for level in ("0.5", "0.68", "0.69"):
        r = client.get(url + level, headers=tester)
        assert (r.status_code, r.json()) == (200, [])


def test_a_brain_position_shows_no_score_and_no_advice_made_from_it(client, db_session, world):
    """The score fell from 90 to 20: the owner's advice says so, a Pro member's is worked out without it."""
    world.held.entry_confidence, world.held.last_confidence = 0.90, 0.20
    world.held.confidence_alert_sent_at = datetime.now(UTC)
    db_session.commit()
    _, owner = _login(db_session, "pv-pos-owner", "owner")
    _, pro = _login(db_session, "pv-pos-pro", "member", "pro")
    set_plans_enabled(db_session, True)
    url = f"{API}/portfolio/positions/detailed?book=bot"

    def row(headers):
        r = client.get(url, headers=headers)
        assert r.status_code == 200, r.text
        return next(p for p in r.json() if p["symbol"] == "PVHELD")

    mine, theirs = row(owner), row(pro)
    assert (mine["entry_confidence"], mine["last_confidence"]) == (0.90, 0.20)
    for key in ("entry_confidence", "last_confidence", "score_band", "entry_decision", "score_now", "score_change"):
        assert theirs[key] is None, key
    assert theirs["score_trail"] == []
    world.held.entry_confidence, world.held.last_confidence = 0.60, 0.95
    world.held.confidence_alert_sent_at = None
    db_session.commit()
    assert row(pro) | {"current_price": None} == theirs | {"current_price": None}, "the answer changed with the score"


def test_nothing_a_member_reads_from_the_brain_changes_with_the_score(client, db_session, world):
    """Same ideas, other scores: a Pro member's answers must be the same, order included."""
    _, pro = _login(db_session, "pv-same", "member", "pro")
    set_plans_enabled(db_session, True)
    urls = ("/brain/runs/pv-now", "/brain/why/PVIDEA", "/brain/changes", "/beginner/stock/PVIDEA")

    def answers():
        out = {}
        for u in urls:
            r = client.get(API + u, headers=pro)
            if r.status_code == 200:
                out[u] = r.json()
        return out

    before = answers()
    assert {"/brain/runs/pv-now", "/brain/why/PVIDEA", "/brain/changes"} <= set(before)
    for d in db_session.query(BrainDecision):
        d.confidence = 0.99 - d.confidence
    db_session.commit()
    after = answers()
    for u in before:
        assert before[u] == after[u], u


@pytest.mark.parametrize(
    ("line", "shown"),
    [
        (score_wording.below_buy_level(0.42, 0.6), brain_score_privacy.BELOW_LEVEL_LINE),
        ("The signals are weak or disagree (confidence 0.42).", brain_score_privacy.WEAK_SIGNALS_LINE),
        ("The model scores this stock 74 out of 100. Buy near 100.", "Buy near 100."),
        ("In an up-trend.", "In an up-trend."),
        ("Target 108, stop 96.", "Target 108, stop 96."),
        ("Price data quality score 0.9 is fine.", "Price data quality score 0.9 is fine."),
        ("Confidence 0.42", None),
        ("Slots are full; your weakest holding is PVHELD.", None),
        (None, None),
    ],
)
def test_the_text_rule(line, shown):
    assert brain_score_privacy.public_line(line) == shown


# ── the independent review's findings: service keys, calibrated evidence, check text ──────────────────────────


@pytest.mark.parametrize("scope", ["read_ops", "read_all", "read_status"])
def test_a_service_key_gets_no_brain_score_from_any_route(client, db_session, world, scope):
    from swing_trade_ml.services import service_keys

    _, raw = service_keys.create_key(db_session, name=f"pv-{scope}", scope=scope, created_by="test")
    db_session.commit()
    set_plans_enabled(db_session, False)
    found, answered = {}, 0
    for url in _reads(world):
        r = client.get(API + url, headers={"X-API-Key": raw})
        if r.status_code != 200:
            continue
        answered += 1
        if leaks := _leaks(_body(r)):
            found[url] = leaks[:4]
    assert answered >= 3
    assert not found, "\n".join(f"{u}: {x}" for u, x in found.items())


def test_the_ops_digest_order_says_nothing_about_the_score(client, db_session, world):
    from swing_trade_ml.services import ops_digest

    _decide(db_session, db_session.get(BrainRun, "pv-now"), "PVZED", 0.97)
    db_session.commit()
    mine = ops_digest.build_digest(db_session, owner=True)["brain"]["latest_run"]["top_ideas"]
    theirs = ops_digest.build_digest(db_session)["brain"]["latest_run"]["top_ideas"]
    assert [i["symbol"] for i in mine][:2] == ["PVZED", "PVIDEA"]
    assert [i["symbol"] for i in theirs][:2] == ["PVIDEA", "PVZED"]
    assert mine[0]["confidence"] == 0.97 and theirs[0]["confidence"] is None
    later = ops_digest.build_digest(db_session)["brain"]["newer_daytime_run"]  # the "why" run after the night
    assert set(later) == {"id", "kind", "as_of", "market_banner", "holdings_by_word"}


def test_only_the_owner_reads_the_trial_journal(client, db_session, world):
    from swing_trade_ml.services import service_keys

    _, raw = service_keys.create_key(db_session, name="pv-journal", scope="read_all", created_by="test")
    db_session.commit()
    url = f"{API}/brain/trial-journal?from={world.day.isoformat()}"
    assert client.get(url, headers={"X-API-Key": raw}).status_code == 403
    _, owner = _login(db_session, "pv-journal-owner", "owner")
    assert client.get(url, headers=owner).status_code == 200


def test_the_calibrated_evidence_is_dropped_whole():
    """Its expected result and its measured band both lead back to the score."""
    from swing_trade_ml.brain.modules.m06_reason.module import _bucket_line

    bucket = {"low": 0.6, "high": 0.65, "mean_p": 0.62, "actual": 0.57, "n": 140}
    honest = _bucket_line({"chosen": "x", "candidates": {"x": {"calibration": [bucket]}}}, 0.62)
    assert "60%" in honest
    head = "Calibrated chance of +8% before -4%: 62%. Expected result after costs: +0.63 R per trade (1 R = the 4% risked)."
    for text in (
        f"{head} {honest}",
        honest,
        f"{head} Combined score 71%; on unseen months scores like it came true about 62% of the time.",
        "This is a ranking, not a probability.",
    ):
        assert brain_score_privacy.public_line(text) is None, text
    similar = "Similar cases: 40 · reached +8% first in 55%. Expected result after costs +0.20 R per trade (1 R = the 4% risked)."
    assert brain_score_privacy.public_line(similar) == similar, "past cases are not the stock's own score"


def test_the_daily_check_names_a_disagreement_without_the_figures():
    bad = {
        "name": CONSISTENCY_CHECK, "ok": False, "severity": "warn", "symbols": ["PVIDEA"],
        "detail": "Scores disagree. PVIDEA 5D ledger_vs_trail: ledger 0.7391 but the score line shows 0.6287.",
    }  # fmt: skip
    other = {"name": "Prices", "ok": True, "detail": "497 of 500 stocks have a price."}
    sets = {"brain_trade": {"picked": 2}, "brain_top5": {"picked": 5}, "brain_over_80": {"picked": 3}}
    record = {"status": "warn", "checks": [bad, other], "trial": {"sets": sets}}
    shown = brain_score_privacy.public_daily_check(record)
    assert not _leaks(shown)
    assert shown["checks"][0]["ok"] is False and shown["checks"][1] == other
    assert shown["trial"]["sets"] == {"brain_trade": {"picked": 2}} and len(record["trial"]["sets"]) == 3
    assert "0.7391" in record["checks"][0]["detail"], "the stored record is not changed"


def _shuffle_scores(db, w):
    """Give every stored Brain score another value and another order; nothing else moves."""
    for d in db.query(BrainDecision):
        d.confidence = round(1.3 - d.confidence, 4)
        d.reasons = [
            score_wording.below_buy_level(d.confidence, BUY_LEVEL),
            f"The signals are weak or disagree (confidence {d.confidence:.2f}).",
            "In an up-trend.",
        ]
        d.evidence_text = f"The model scores this stock {d.confidence * 100:.0f} out of 100 against a buy level of 83. Buy near 100."
    for p in db.query(Position).filter_by(strategy_id=w.brain.id):
        p.entry_confidence, p.last_confidence = 0.91, 0.12
    for t in db.query(PositionScore):
        t.score = 0.13
    for sig in db.query(Signal).filter_by(strategy_id=w.brain.id):
        sig.confidence = round(1.3 - sig.confidence, 4)
        sig.features = {**sig.features, "probability": sig.confidence}
        sig.reason = f"The model scores this stock {sig.confidence * 100:.0f} out of 100 against a buy level of 83."
    db.commit()


@pytest.mark.parametrize(
    ("role", "plan", "plans_on"),
    [("member", "free", True), ("member", "pro", True), ("tester", "free", True), ("tester", "free", False)],
)
def test_no_answer_changes_when_the_brain_scores_change(client, db_session, world, role, plan, plans_on):
    """The indirect check, on every GET route: if a score moved a word, an order, a count or a colour, the answer
    would change with it. Routes whose answer changes by itself between two equal reads (clocks, load) are compared
    without those parts."""
    _signal(db_session, world.brain, world.inst["PVOTHER"], world.idea)
    db_session.query(Signal).filter_by(instrument_id=world.inst["PVOTHER"].id).one().confidence = 0.4021
    user, headers = _login(db_session, f"pv-inv-{role}-{plan}-{plans_on}", role, plan)
    _save_idea(db_session, user, world)
    set_plans_enabled(db_session, plans_on)

    def flat(value, path=""):
        if isinstance(value, dict):
            return {k2: v2 for k, v in value.items() for k2, v2 in flat(v, f"{path}.{k}").items()}
        if isinstance(value, list):
            return {k2: v2 for i, v in enumerate(value) for k2, v2 in flat(v, f"{path}[{i}]").items()}
        return {path: value}

    def answers():
        out = {}
        for url in _reads(world):
            r = client.get(API + url, headers=headers)
            out[url] = (r.status_code, flat(_body(r)))
        return out

    first, again = answers(), answers()
    _shuffle_scores(db_session, world)
    moved = answers()
    changed = {}
    for url, (code, body) in again.items():
        noisy = {k for k in body.keys() | first[url][1].keys() if body.get(k) != first[url][1].get(k)}
        now = moved[url][1]
        diff = [k for k in body.keys() | now.keys() if k not in noisy and body.get(k) != now.get(k)]
        diff = [k for k in diff if not _STAMP.fullmatch(str(now.get(k)))]
        if diff or code != moved[url][0]:
            changed[url] = [(k, body.get(k), now.get(k)) for k in diff[:4]]
    assert not changed, "\n".join(f"{u}: {x}" for u, x in changed.items())


def test_a_signed_out_caller_gets_no_brain_score(client, db_session, world):
    for url in _reads(world):
        r = client.get(API + url)
        assert not _leaks(_body(r)), url


#: Reads that answer neither 200 nor "not allowed" in this world, and why that hides nothing.
NOTHING_TO_READ = {
    "/account/deletion": "billing and account features are off here",
    "/account/export": "billing and account features are off here",
    "/admin/users/1/grants": "switched off; an admin route",
    "/billing/me": "billing is off",
    "/billing/plans": "billing is off",
    "/auth/google/callback": "sign-in step",
    "/auth/google/login": "sign-in step",
    "/auth/kite/callback": "sign-in step",
    "/auth/kite/login": "sign-in step",
    "/compare": "read again with its parameters",
    "/market-data/ltp": "read again with its parameters",
    "/me/watchlist/search": "read again with its parameters",
    "/ml/predictions/accuracy/horizon": "read again with its parameters",
    "/market-data/quote/PVIDEA": "a live price only",
    "/ml/predictions/accuracy/horizon?horizon_days=5": "no version 1 model here",
    "/me/screens/1": "no saved screen; the sweep above makes one",
    "/me/screens/1/digest": "no saved screen; the sweep above makes one",
    "/ml/models/active": "no version 1 model here",
    "/ml/models/1": "no version 1 model here",
    "/orders/1": "no order here",
}


def test_every_read_is_really_read_or_explained(client, db_session, world):
    """A sweep that skips a route proves nothing about it: each one answers, refuses, or is named above."""
    _, tester = _login(db_session, "pv-cover", "tester")
    set_plans_enabled(db_session, False)
    skipped = {}
    for url in _reads(world):
        code = client.get(API + url, headers=tester).status_code
        if code not in (200, 401, 403):
            skipped[url] = code
    assert set(skipped) <= set(NOTHING_TO_READ), {u: c for u, c in skipped.items() if u not in NOTHING_TO_READ}


def test_an_average_never_covers_a_brain_signal_for_anyone_but_the_owner(client, db_session, world):
    """The mean of a group of one is that signal's score. The Brain's rows are left out, not hidden in a total."""
    _, owner = _login(db_session, "pv-cal-owner", "owner")
    _, tester = _login(db_session, "pv-cal-tester", "tester")
    set_plans_enabled(db_session, False)
    for url in (f"{API}/ml/calibration?strategy_id={world.brain.id}", f"{API}/ml/calibration"):
        mine, theirs = client.get(url, headers=owner).json(), client.get(url, headers=tester).json()
        assert mine["total_scored"] == 1 and mine["brier_score"] is not None
        assert theirs["total_scored"] == 0 and theirs["brier_score"] is None


def test_failure_text_and_the_score_check_are_the_owners_only(client, db_session, world):
    _, owner = _login(db_session, "pv-err-owner", "owner")
    _, pro = _login(db_session, "pv-err-pro", "member", "pro")
    set_plans_enabled(db_session, True)

    def read(url, who):
        r = client.get(API + url, headers=who)
        assert r.status_code == 200, (url, r.text[:200])
        return r.json()

    assert str(IDEA) in read("/brain/health", owner)["last_run"]["error"]
    health = read("/brain/health", pro)
    assert health["last_run"]["error"] == brain_score_privacy.RUN_FAILED
    assert health["modules_dropped"][0]["reason"] == "bad output"
    assert read("/brain/runs/pv-failed", pro)["error"] == brain_score_privacy.RUN_FAILED
    assert read("/brain/runs/pv-now", pro)["error"] is None

    def checks(who):
        return {c["check"] for d in read("/brain/runs/pv-now", who)["decisions"] for c in d["checks"] or []}

    assert checks(owner) == {"model_opinion", "data_quality"}
    assert checks(pro) == {"data_quality"}, "pass or block says which side of the buy level the score is on"


def test_a_list_of_signals_never_holds_the_brains_rows_for_anyone_but_the_owner(client, db_session, world):
    """The Brain's signals are saved best score first: their order, id and time are the ranking itself."""
    _, owner = _login(db_session, "pv-rows-owner", "owner")
    _, tester = _login(db_session, "pv-rows-tester", "tester")
    set_plans_enabled(db_session, False)
    for path in ("/signals", "/signals/latest?symbol=PVIDEA", "/signals/track-record", f"/strategies/{world.brain.id}/signals"):
        assert "PVIDEA" in client.get(API + path, headers=owner).text, path
        assert client.get(API + path, headers=tester).json() == [], path


def test_the_ops_digest_keeps_the_owners_pause_reason_and_failure_text_private(client, db_session, world):
    from swing_trade_ml.services import ops_digest

    mine = ops_digest.build_digest(db_session, owner=True)["brain"]
    theirs = ops_digest.build_digest(db_session)["brain"]
    assert PAUSE_REASON in mine["newer_daytime_run"]["market_banner"]["headline"] and PAUSE_REASON not in str(theirs)
    assert str(IDEA) in str(mine["runs_today"]) and str(IDEA) not in str(theirs["runs_today"])
    assert theirs["newer_daytime_run"]["market_banner"]["headline"] == "New buys are paused."


# ── the last review's findings: stocks named as weaker, count of checks, orders, direct cover ─────────────────


def test_the_stored_check_does_not_name_stocks_that_lost_to_stronger_ones(client, db_session, world):
    """The text is made by the real check, so a change of its wording fails here."""
    from types import SimpleNamespace
    from unittest.mock import patch

    from swing_trade_ml.brain import validation
    from swing_trade_ml.services import brain_daily_check

    weaker = SimpleNamespace(symbol="PVOTHER", comparable=False, ok=False, problems=[])
    same = SimpleNamespace(symbol="PVHELD", comparable=True, ok=True, problems=[])
    differs = SimpleNamespace(symbol="PVHELD", comparable=True, ok=False, problems=["WHY says WAIT"])
    for results in ([weaker], [weaker, same], [weaker, differs]):
        with patch.object(validation, "stored_why_integrity", return_value=(object(), results)):
            row = brain_daily_check.check_why_answers(db_session)
        assert "PVOTHER" in row["detail"] and "stronger" in row["detail"]
        shown = brain_score_privacy.public_daily_check({"checks": [row]})["checks"][0]
        assert "PVOTHER" not in str(shown) and "stronger" not in shown["detail"], shown
        assert shown["detail"], "the rest of the check stays"
        assert ("PVHELD" in shown["detail"]) == (len(results) == 2)


def test_the_stored_check_counts_no_check_that_follows_the_score():
    counts = {"model_opinion": {"BLOCK": 2}, "risk_gate": {"SKIPPED": 2}, "data_quality": {"PASS": 3}}
    record = {"checks": [], "run": {"check_counts": counts}}
    assert brain_score_privacy.public_daily_check(record)["run"]["check_counts"] == {"data_quality": {"PASS": 3}}
    assert len(record["run"]["check_counts"]) == 3, "the stored record is not changed"


def test_a_signal_past_the_daily_slot_does_not_say_that_another_was_stronger(db_session, world):
    from swing_trade_ml.services import execution

    signal = db_session.query(Signal).filter_by(instrument_id=world.inst["PVIDEA"].id).one()
    execution._mark_beyond_slot(signal, "ONE_PER_DAY")
    assert "stronger" in signal.rejection_reason
    shown = brain_score_privacy.public_line(signal.rejection_reason)
    assert shown.startswith(execution.BEYOND_SLOT_PREFIX) and "stronger" not in shown


def test_the_digest_does_not_say_which_brain_idea_took_the_slot(db_session, world, monkeypatch):
    """Ideas are tried best score first: the one without a "slot taken" note would be the strongest."""
    from types import SimpleNamespace

    from swing_trade_ml.services import execution, ops_digest, recommendation_status

    monkeypatch.setattr(recommendation_status, "classify_signal", lambda *a: SimpleNamespace(actionable=True))
    _signal(db_session, world.brain, world.inst["PVOTHER"], world.idea)
    now = datetime.now(UTC)
    for sig in db_session.query(Signal).filter_by(strategy_id=world.brain.id):
        sig.generated_at = now
    second = db_session.query(Signal).filter_by(instrument_id=world.inst["PVOTHER"].id).one()
    execution._mark_beyond_slot(second, "ONE_PER_DAY")
    db_session.commit()

    def notes(owner):
        rows = ops_digest.build_digest(db_session, owner=owner)["v1_scan"]["top_buy_signals"]
        return {r["symbol"]: r["blocked_because"] for r in rows}

    assert "slot" in notes(True)["PVOTHER"]
    theirs = notes(False)
    assert {"PVIDEA", "PVOTHER"} <= set(theirs) and set(theirs.values()) == {None}


def test_an_order_does_not_give_a_brain_signals_id(client, db_session, world):
    """The ids of a day's Brain signals follow their scores. The rest of the order is unchanged."""
    from swing_trade_ml.services import service_keys

    signal = db_session.query(Signal).filter_by(instrument_id=world.inst["PVIDEA"].id).one()
    plain = _strategy(db_session, "pv_order_plain", "ml_swing")
    _signal(db_session, plain, world.inst["PVIDEA"], world.idea)
    own = db_session.query(Signal).filter_by(strategy_id=plain.id).one()
    orders = [
        Order(
            signal_id=sig.id, strategy_id=s.id, instrument_id=world.inst["PVIDEA"].id, mode="paper",
            transaction_type="BUY", quantity=1, placed_at=datetime.now(UTC),
        )
        for s, sig in ((world.brain, signal), (plain, own), (plain, signal))
    ]  # fmt: skip
    db_session.add_all(orders)
    db_session.commit()
    brains, plains, mixed = (o.id for o in orders)
    _, owner = _login(db_session, "pv-order-owner", "owner")
    _, raw = service_keys.create_key(db_session, name="pv-order-key", scope="read_all", created_by="test")
    set_plans_enabled(db_session, False)

    def read(who):
        listed = {o["id"]: o for o in client.get(f"{API}/orders", headers=who).json()}
        assert listed[brains] == client.get(f"{API}/orders/{brains}", headers=who).json()
        return listed

    mine, theirs = read(owner), read({"X-API-Key": raw})
    assert mine[brains]["signal_id"] == mine[mixed]["signal_id"] == signal.id
    assert mine[plains]["signal_id"] == own.id
    for each in (brains, mixed):
        assert theirs[each] == {**mine[each], "signal_id": None}
    assert theirs[plains] == mine[plains]


def test_a_saved_brain_signal_gives_its_day_only(db_session, world):
    from swing_trade_ml.services import saved_idea_outcomes

    signal = db_session.query(Signal).filter_by(instrument_id=world.inst["PVIDEA"].id).one()
    signal.created_at = datetime(2026, 12, 30, 19, 7, 5, tzinfo=IST)
    mine = saved_idea_outcomes._signal_evidence(signal, owner=True)
    theirs = saved_idea_outcomes._signal_evidence(signal)
    assert (mine["signal_id"], mine["score"]) == (signal.id, SIGNAL) and "19:07:05" in mine["published_at"]
    hidden = {"signal_id": None, "score": None, "published_at": "2026-12-30T00:00:00+05:30"}
    assert theirs == {**mine, **hidden}


def test_the_stage_answer_hides_a_failures_own_text(client, db_session, world, monkeypatch):
    from swing_trade_ml.api.v1.endpoints import brain_golive
    from swing_trade_ml.services import service_keys

    text = f"DataError: confidence {IDEA}"
    monkeypatch.setattr(brain_golive.stage, "stage_overview", lambda db: {"stage": "shadow", "trial": {"error": text}})
    _, owner = _login(db_session, "pv-stage-owner", "owner")
    _, raw = service_keys.create_key(db_session, name="pv-stage", scope="read_status", created_by="test")
    db_session.commit()
    assert client.get(f"{API}/brain/stage", headers=owner).json()["trial"]["error"] == text
    r = client.get(f"{API}/brain/stage", headers={"X-API-Key": raw})
    assert (r.status_code, r.json()["trial"]["error"]) == (200, brain_score_privacy.RUN_FAILED)


def test_only_the_owner_reads_the_alert_preview(client, db_session, world):
    from swing_trade_ml.services import service_keys

    _, raw = service_keys.create_key(db_session, name="pv-preview", scope="read_all", created_by="test")
    db_session.commit()
    url = f"{API}/brain/runs/pv-now/alerts"
    assert client.get(url, headers={"X-API-Key": raw}).status_code == 403
    _, owner = _login(db_session, "pv-preview-owner", "owner")
    assert client.get(url, headers=owner).status_code == 200


@pytest.mark.parametrize("path", ["/signals/picks", "/signals/buy-list"])
def test_a_list_gives_the_day_of_a_brain_signal_not_its_time(client, db_session, world, path, monkeypatch):
    monkeypatch.setattr(signals_api, "_brain_not_actionable", lambda *a: False)
    _, tester = _login(db_session, "pv-time-tester", "tester")
    set_plans_enabled(db_session, False)
    rows = [r for r in client.get(API + path, headers=tester).json() if r["symbol"] == "PVIDEA"]
    assert rows
    for row in rows:
        at = datetime.fromisoformat(row["generated_at"]).astimezone(IST)
        assert at.time() == time(0, 0)


# ── the final audit's findings ────────────────────────────────────────────────────────────────────────────────


def test_a_hand_recorded_entry_cannot_copy_a_brain_score_to_another_strategy(client, db_session, world):
    """A position is hidden by its own strategy: a Brain signal's score on another strategy's position would show."""
    signal = db_session.query(Signal).filter_by(instrument_id=world.inst["PVIDEA"].id).one()
    plain = _strategy(db_session, "pv_hand_plain", "ml_swing")
    _signal(db_session, plain, world.inst["PVOTHER"], world.idea)
    own = db_session.query(Signal).filter_by(strategy_id=plain.id).one()
    db_session.commit()
    _, owner = _login(db_session, "pv-hand-owner", "owner")

    def record(strategy, inst, signal_id):
        body = {"strategy_id": strategy.id, "instrument_id": inst.id, "quantity": 1, "entry_price": 100.0, "signal_id": signal_id}
        return client.post(f"{API}/portfolio/positions/manual", headers=owner, json=body)

    refused = record(plain, world.inst["PVIDEA"], signal.id)
    assert refused.status_code == 422 and "Brain" in refused.json()["detail"]
    assert db_session.query(Position).filter_by(strategy_id=plain.id).count() == 0
    db_session.refresh(signal)
    assert not signal.was_executed
    assert record(plain, world.inst["PVOTHER"], own.id).status_code == 201, "its own signal works as before"
    assert record(world.brain, world.inst["PVIDEA"], signal.id).status_code == 201, "the Brain's own book too"


PAUSED = f"New buys are paused: {PAUSE_REASON}. Existing positions still sell normally."
SCAN = {"status": "complete", "blocked": [{"rule": "HALTED", "count": 3, "reason": PAUSED}, {"rule": "SECTOR", "count": 1, "reason": "Sector is full."}]}


def test_the_digest_never_quotes_the_owners_pause_reason_or_the_ranking(db_session, world, monkeypatch):
    from swing_trade_ml.services import ops_digest, what_would_change
    from swing_trade_ml.workers import heartbeat

    monkeypatch.setattr(heartbeat, "read_last_scan", lambda: SCAN)
    paused, ranked = what_would_change.RISK_PREFIX + PAUSED, what_would_change.RISK_PREFIX + "Only the 2 strongest ideas were approved."
    world.idea.reasons = [paused]
    other = db_session.query(BrainDecision).filter_by(run_id="pv-now", symbol="PVOTHER").one()
    other.reasons = [ranked, "In an up-trend."]
    db_session.commit()

    def read(owner):
        d = ops_digest.build_digest(db_session, owner=owner)
        return {i["symbol"]: i["why"] for i in d["brain"]["latest_run"]["top_ideas"]}, d["v1_scan"]["last_scan_result"], str(d)

    why, scan, _ = read(True)
    assert (why["PVIDEA"], why["PVOTHER"], scan) == (paused, ranked, SCAN)
    why, scan, text = read(False)
    assert PAUSE_REASON not in text and "strongest" not in str(why)
    assert [(b["rule"], b["count"], b["reason"]) for b in scan["blocked"]] == [("HALTED", 3, None), ("SECTOR", 1, None)]
    assert SCAN["blocked"][0]["reason"] == PAUSED, "the stored record is not changed"


def test_the_status_page_keeps_the_owners_pause_reason_private(client, db_session, world, monkeypatch):
    from swing_trade_ml.api.v1.endpoints import system
    from swing_trade_ml.services import service_keys

    monkeypatch.setattr(system.heartbeat, "read_last_scan", lambda: SCAN)
    _, owner = _login(db_session, "pv-status-owner", "owner")
    _, raw = service_keys.create_key(db_session, name="pv-status", scope="read_status", created_by="test")
    db_session.commit()
    answers = [client.get(f"{API}/status", headers=h) for h in (owner, {"X-API-Key": raw})]
    assert [r.status_code for r in answers] == [200, 200], answers[1].text
    mine, theirs = (r.json() for r in answers)
    assert mine["last_scan_result"] == SCAN
    assert PAUSE_REASON not in str(theirs)
    shown = theirs["last_scan_result"]["blocked"]
    assert [b["reason"] for b in shown] == [public_verdict.PUBLIC_PAUSE_LINE, "Sector is full."]


def test_a_member_is_not_told_which_of_two_similar_stocks_was_judged_first(client, db_session, world):
    """The note is made by the real allocator. Only the weaker stock carries it, so it is left out whole."""
    from swing_trade_ml.brain.modules.m07_risk.allocator import Candidate
    from test_brain_m14_portfolio import _allocate

    twins = [Candidate("PVOTHER", 100, 0.9, None), Candidate("PVIDEA", 100, 0.8, None)]
    note = _allocate(twins, [("PVOTHER", "PVIDEA")], slots=5)[0]["PVIDEA"].note
    assert note.startswith("Judged after PVOTHER")
    world.idea.reasons = [note, "In an up-trend."]
    db_session.commit()
    _, owner = _login(db_session, "pv-twin-owner", "owner")
    _, pro = _login(db_session, "pv-twin-pro", "member", "pro")
    set_plans_enabled(db_session, True)
    for url in ("/brain/runs/pv-now", "/brain/runs/latest?kind=nightly"):
        mine, theirs = (client.get(API + url, headers=h) for h in (owner, pro))
        assert mine.status_code == theirs.status_code == 200, url
        assert note in mine.text and "up-trend" in theirs.text, url
        assert "Judged after" not in theirs.text and "moved closely" not in theirs.text, url


def _refused_while_paused(db, w, monkeypatch):
    """A version 1 BUY refused by the real risk check while the owner has paused buying, and one refused otherwise."""
    from swing_trade_ml.services import risk, system_state

    monkeypatch.setattr(system_state, "is_entries_halted", lambda db: True)
    monkeypatch.setattr(system_state, "get_state", lambda db: type("S", (), {"halt_reason": PAUSE_REASON})())
    verdict = risk.check_entry(
        db=db, mode="paper", instrument_id=w.inst["PVIDEA"].id, price=100.0, stop_loss=96.0,
        portfolio_value=1e6, available_cash=1e6, strategy=None,
    )  # fmt: skip
    assert PAUSE_REASON in verdict.reason
    plain = _strategy(db, "swing_v1_paused", "ml_swing")
    for symbol, why in (("PVIDEA", verdict.reason), ("PVOTHER", "Sector is full.")):
        _signal(db, plain, w.inst[symbol], w.idea)
        row = db.query(Signal).filter_by(strategy_id=plain.id, instrument_id=w.inst[symbol].id).one()
        row.rejection_reason, row.features, row.reason, row.generated_at = why, {}, "plain", datetime.now(UTC)
    db.commit()
    return plain, verdict.reason


def test_a_refused_buy_does_not_quote_the_owners_pause_reason(client, db_session, world, monkeypatch):
    from swing_trade_ml.services import ops_digest

    plain, full = _refused_while_paused(db_session, world, monkeypatch)
    _, owner = _login(db_session, "pv-refused-owner", "owner")
    _, tester = _login(db_session, "pv-refused-tester", "tester")
    set_plans_enabled(db_session, False)

    def notes(rows, key="rejection_reason"):
        return {r.get("tradingsymbol") or r["symbol"]: r[key] for r in rows if r.get("strategy_id", plain.id) == plain.id}

    for path in ("/signals", "/signals/latest", f"/strategies/{plain.id}/signals"):
        mine, theirs = (client.get(API + path, headers=h) for h in (owner, tester))
        assert mine.status_code == theirs.status_code == 200, path
        assert full in mine.text and PAUSE_REASON not in theirs.text, path
        shown = notes(theirs.json())
        assert (shown["PVIDEA"], shown["PVOTHER"]) == (public_verdict.PUBLIC_PAUSE_LINE, "Sector is full."), path

    def digest(is_owner):
        rows = ops_digest.build_digest(db_session, owner=is_owner)["v1_scan"]["top_buy_signals"]
        return {r["symbol"]: r["blocked_because"] for r in rows if r["strategy"] == plain.name}

    assert digest(True) == {"PVIDEA": full, "PVOTHER": "Sector is full."}
    assert digest(False) == {"PVIDEA": public_verdict.PUBLIC_PAUSE_LINE, "PVOTHER": "Sector is full."}


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        (PAUSED, public_verdict.PUBLIC_PAUSE_LINE),
        ("Owner paused new buys: gone. Back on 5 Jan.", public_verdict.PUBLIC_PAUSE_LINE),
        ("New buys are paused by the exchange until Monday", "New buys are paused by the exchange until Monday"),
        (f"{public_verdict.OWNER_PAUSE_MARK}.", f"{public_verdict.OWNER_PAUSE_MARK}."),
        ("New buys are paused: gone. Back on 5 Jan. Existing positions still sell normally.", public_verdict.PUBLIC_PAUSE_LINE),
        (f"Blocked by a risk limit (practice evidence only): {PAUSED}", f"Blocked by a risk limit (practice evidence only): {public_verdict.PUBLIC_PAUSE_LINE}"),
        ("Sector is full.", "Sector is full."),
        (None, None),
    ],
)
def test_the_pause_rule(text, shown):
    assert public_verdict.without_pause_reason(text) == shown


# ── the owner's typed pause reason, planted everywhere it can be stored and looked for on every route ─────────

TYPED = "Zebracrossing trip. Private quokka matter"  # two sentences: a filter by sentence would keep the second
TYPED_WORDS = re.compile("zebracrossing|quokka", re.IGNORECASE)
#: The safety pages exist to show the pause and its reason, and only the owner opens them.
SAFETY_PAGES = {"/safety/state", "/safety/risk-events"}


def _pause_everywhere(db, w, monkeypatch):
    """The reason as each real writer words it, in every stored place."""
    from types import SimpleNamespace

    from swing_trade_ml.services import risk, system_state, what_would_change
    from swing_trade_ml.workers import heartbeat

    system_state.halt(db, TYPED, "owner")
    refused = risk.check_entry(
        db=db, mode="paper", instrument_id=w.inst["PVIDEA"].id, price=100.0, stop_loss=96.0,
        portfolio_value=1e6, available_cash=1e6, strategy=None,
    ).reason  # fmt: skip
    headline = f"{public_verdict.OWNER_PAUSE_MARK}: {TYPED}."
    assert TYPED in refused
    wordings = {
        "PVIDEA": score_wording.good_score_refused(IDEA, refused),  # brain/fallbacks.py
        "PVOTHER": what_would_change.RISK_PREFIX + refused,  # brain m08
        "PVHELD": headline,  # brain/constitution.py
    }
    for d in db.query(BrainDecision):
        text = wordings.get(d.symbol, refused)
        d.reasons, d.downgraded_from, d.downgrade_reason, d.evidence_text = [text, "In an up-trend."], "TRADE", text, text
    for run in db.query(BrainRun):
        run.banner_mode, run.banner_headline = "NO_NEW_TRADES", headline
    plain = _strategy(db, "swing_v1_typed", "ml_swing")
    for symbol in ("PVIDEA", "PVOTHER"):
        _signal(db, plain, w.inst[symbol], w.idea)
    for sig in db.query(Signal):
        sig.rejection_reason, sig.generated_at = refused, datetime.now(UTC)
        if sig.strategy_id == plain.id:
            sig.features, sig.reason = {}, "plain"
    system_state.record_risk_event(
        db, mode="paper", rule="HALTED", reason=refused, strategy_id=plain.id, instrument_id=w.inst["PVIDEA"].id,
        symbol="PVIDEA", amount_inr=None,
    )  # fmt: skip
    scan = {"status": "complete", "blocked": [{"rule": "HALTED", "count": 1, "reason": refused}]}
    monkeypatch.setattr(heartbeat, "read_last_scan", lambda: scan)
    db.commit()
    return SimpleNamespace(urls=[*_reads(w), f"/strategies/{plain.id}/signals", *sorted(SAFETY_PAGES)])


def _typed(client, urls, headers):
    answers = {u: client.get(API + u, headers=headers) for u in urls}
    return {u for u, r in answers.items() if r.status_code == 200}, {u for u, r in answers.items() if TYPED_WORDS.search(r.text)}


def test_the_owner_reads_the_typed_pause_reason(client, db_session, world, monkeypatch):
    """The control: the reason really is behind these routes."""
    urls = _pause_everywhere(db_session, world, monkeypatch).urls
    _, owner = _login(db_session, "pv-typed-owner", "owner")
    _, found = _typed(client, urls, owner)
    wanted = {"/brain/runs/pv-now", "/brain/why/PVIDEA", "/brain/changes", "/signals", "/signals/latest", "/ops/digest", "/status"}
    assert wanted | SAFETY_PAGES <= found, (wanted | SAFETY_PAGES) - found


@pytest.mark.parametrize(
    ("who", "plan", "plans_on"),
    [
        ("member", "free", True), ("member", "pro", True), ("member", "pro", False), ("tester", "free", True),
        ("tester", "free", False), ("read_status", None, True), ("read_ops", None, True), ("read_all", None, True),
    ],
)  # fmt: skip
def test_nobody_else_reads_the_typed_pause_reason_on_any_route(client, db_session, world, monkeypatch, who, plan, plans_on):
    from swing_trade_ml.services import service_keys

    urls = _pause_everywhere(db_session, world, monkeypatch).urls
    if plan is None:
        _, raw = service_keys.create_key(db_session, name=f"pv-typed-{who}", scope=who, created_by="test")
        headers = {"X-API-Key": raw}
    else:
        user, headers = _login(db_session, f"pv-typed-{who}-{plan}-{plans_on}", who, plan)
        _save_idea(db_session, user, world)
    set_plans_enabled(db_session, plans_on)
    answered, found = _typed(client, urls, headers)
    assert len(answered) >= 2
    assert not found and not answered & SAFETY_PAGES


def test_a_refusal_after_the_score_is_scrubbed_like_any_other(db_session):
    """The fallback puts the score before the risk check's sentence; its account figures are private too."""
    line = score_wording.good_score_refused(0.71, "Not enough cash: buying costs ₹50,000 including charges, and you have ₹1,234. Add money.")
    for shown in (
        public_verdict.scrub_reasons([line, "In an up-trend."]),
        [public_verdict.public_fields(kind="idea", word="WATCH", downgraded_from="TRADE", downgrade_reason=line, reasons=[])["downgrade_reason"]],
    ):
        assert shown[0] == public_verdict.PUBLIC_RISK_LINE and "1,234" not in str(shown) and "Add money" not in str(shown)
