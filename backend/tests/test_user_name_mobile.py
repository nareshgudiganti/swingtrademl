"""Task 1.2: name and mobile on the user record (data layer + validation only)."""

from __future__ import annotations

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text

from swing_trade_ml.core.mobile import normalise_full_name, normalise_mobile
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.session import User

BACKEND = Path(__file__).parents[1]


@pytest.mark.parametrize(
    "raw",
    [
        "9876543210",
        "98765 43210",
        " 9876543210 ",
        "+91 98765 43210",
        "+919876543210",
        "91-9876543210",
        "91 9876543210",
        "919876543210",
        "09876543210",
        "0 98765-43210",
        "0091 9876543210",
        "(98765) 43210",
    ],
)
def test_valid_mobile_forms_become_ten_digits(raw):
    assert normalise_mobile(raw) == "9876543210"


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "5876543210",  # must start 6-9
        "0123456789",
        "987654321",  # 9 digits
        "98765432101",  # 11 digits, no valid prefix
        "+1 9876543210",  # other country
        "+44 9876543210",
        "98765abc10",
        "98765-43210x",
        "+91",
        "0000000000",
        None,
        9876543210,
    ],
)
def test_invalid_mobile_is_refused(raw):
    with pytest.raises(ValueError):
        normalise_mobile(raw)


def test_mobile_starting_six_to_nine_all_accepted():
    for first in "6789":
        assert normalise_mobile(f"{first}123456789") == f"{first}123456789"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Asha Rao", "Asha Rao"),
        ("  Asha   Rao  ", "Asha Rao"),
        ("Asha\tRao", "Asha Rao"),
        ("A.B. Kumar-Singh", "A.B. Kumar-Singh"),
        ("Ravi", "Ravi"),
        ("అనిల్ కుమార్", "అనిల్ కుమార్"),
        ("A1 Kumar", "A1 Kumar"),
        ("x" * 80, "x" * 80),
    ],
)
def test_valid_names_are_tidied(raw, expected):
    assert normalise_full_name(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ["", "   ", "A", " A ", "x" * 81, "12345", "12 34", "Asha\x00Rao", "Asha\x07", "Asha\u202eRao", None, 5],
)
def test_invalid_names_are_refused(raw):
    with pytest.raises(ValueError):
        normalise_full_name(raw)


def test_single_migration_head_and_parent():
    script = ScriptDirectory.from_config(Config(str(BACKEND / "alembic.ini")))
    heads = script.get_heads()
    assert heads == ["featsnaphist01"]  # copies of corrected feature snapshots (V2-M01-T04 D2)
    assert script.get_revision("featsnaphist01").down_revision == "stratsym01"  # dated symbols (V2-M01-T07 S3)
    assert script.get_revision("stratsym01").down_revision == "scanatt01"  # scan attempts (V2-M01-T03 S3)
    assert script.get_revision("scanatt01").down_revision == "capreg01"  # the capability registry (#335)
    assert script.get_revision("capreg01").down_revision == "forward01"  # the paper forward observation tables (#284)
    assert script.get_revision("forward01").down_revision == "brainhzmem01"  # per-horizon memory (#697 L4)
    assert script.get_revision("brainhzmem01").down_revision == "pospolicy01"
    assert script.get_revision("pospolicy01").down_revision == "brainhzout01"
    assert script.get_revision("brainhzout01").down_revision == "brainhz01"
    assert script.get_revision("brainhz01").down_revision == "growwsecid01"
    assert script.get_revision("growwsecid01").down_revision == "simulation03"
    assert script.get_revision("simulation03").down_revision == "growwbackfill01"
    assert script.get_revision("growwbackfill01").down_revision == "braindecevid01"
    assert script.get_revision("braindecevid01").down_revision == "scorerecipe01"
    assert script.get_revision("scorerecipe01").down_revision == "growwfills01"  # #616 on Groww fills
    assert script.get_revision("growwfills01").down_revision == "cofilings01"
    assert script.get_revision("cofilings01").down_revision == "growwreview01"
    assert script.get_revision("growwreview01").down_revision == "growwsync01"
    assert script.get_revision("growwsync01").down_revision == "savedscreen01"
    assert script.get_revision("savedscreen01").down_revision == "scanrank02"
    assert script.get_revision("scanrank02").down_revision == "scanrank01"
    assert script.get_revision("scanrank01").down_revision == "secid01"
    assert script.get_revision("secid01").down_revision == "signalkey01"  # security_id columns (#389)
    assert script.get_revision("savedscreen01").down_revision == "scanrank02"
    assert script.get_revision("scanrank02").down_revision == "scanrank01"
    assert script.get_revision("scanrank01").down_revision == "secid01"
    assert script.get_revision("secid01").down_revision == "signalkey01"  # security_id columns (#389)
    assert script.get_revision("signalkey01").down_revision == "simulation02"  # signals.signal_key (#360)
    assert script.get_revision("simulation02").down_revision == "modswitch01"  # momentum rule ref (#321)
    assert script.get_revision("modswitch01").down_revision == "simulation01"  # the module switches (#291)
    assert script.get_revision("simulation01").down_revision == "horizon01"  # the simulation tables (#321)
    assert script.get_revision("horizon01").down_revision == "identity01"  # the horizon records (#387)
    assert script.get_revision("identity01").down_revision == "wlsales01"
    # sold records sit on acctdelete01, which joins servicekeys01 and adminmfa01
    assert script.get_revision("wlsales01").down_revision == "acctdelete01"
    assert script.get_revision("billing01").down_revision == "authtokens01"
    assert script.get_revision("authtokens01").down_revision == "usernamemob01"
    assert script.get_revision("usernamemob01").down_revision == "mergeheads01"
    assert set(script.get_revision("mergeheads01").down_revision) == {"ownerprivate01", "f11m0d3l5c0r3"}


def test_model_columns_are_nullable_and_mobile_not_unique():
    cols = User.__table__.c
    assert cols.full_name.nullable and cols.mobile.nullable
    assert cols.mobile.type.length == 10
    assert cols.full_name.type.length == 80
    assert cols.email_verified_at.nullable
    assert not cols.mobile.unique
    assert not any([c.name for c in i.columns] == ["mobile"] for i in User.__table__.indexes)


def _user(name, **kw):
    return User(username=name, email=f"{name}@example.com", hashed_password="x", **kw)


def test_two_users_without_mobile_are_allowed(db_session):
    db_session.add_all([_user("nm_a"), _user("nm_b")])
    db_session.flush()


def test_duplicate_mobile_is_allowed(db_session):
    db_session.add_all([_user("nm_c", mobile="9876543210"), _user("nm_d", mobile="9876543210")])
    db_session.flush()


def test_email_verified_at_defaults_to_null(db_session):
    u = _user("nm_e")
    db_session.add(u)
    db_session.flush()
    db_session.refresh(u)
    assert u.email_verified_at is None


def test_local_user_with_null_verification_still_works(client, db_session):
    u = _user("nm_login")
    db_session.add(u)
    db_session.flush()
    token = create_access_token(u.username, {"uid": u.id, "tv": 0})
    r = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200
    assert r.json()["email_verified_at"] is None


def _load_migration(conn):
    path = BACKEND / "alembic/versions/20261110_1000_user_name_mobile.py"
    spec = spec_from_file_location("user_name_mobile_migration", path)
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert migration.down_revision == "mergeheads01"
    migration.op = Operations(MigrationContext.configure(conn))
    return migration


def test_migration_downgrade_then_upgrade(db_session):
    conn = db_session.connection()  # inside the test's transaction: rolled back afterwards
    migration = _load_migration(conn)
    migration.downgrade()
    cols = {c["name"] for c in inspect(conn).get_columns("users")}
    assert not {"full_name", "mobile", "email_verified_at"} & cols
    migration.upgrade()
    migration.upgrade()  # safe to run twice
    cols = {c["name"] for c in inspect(conn).get_columns("users")}
    assert {"full_name", "mobile", "email_verified_at"} <= cols
    assert "ix_users_mobile" not in {i["name"] for i in inspect(conn).get_indexes("users")}
    migration.downgrade()
    migration.upgrade()


def test_migration_marks_only_google_users_with_email_verified(db_session):
    conn = db_session.connection()
    migration = _load_migration(conn)
    for name, provider, email in [
        ("mg_google", "google", "g@example.com"),
        ("mg_google_noemail", "google", None),
        ("mg_local", "local", "l@example.com"),
    ]:
        db_session.add(User(username=name, email=email, hashed_password="x", auth_provider=provider))
    db_session.flush()
    migration.downgrade()  # drop the columns; upgrade re-adds them and runs the backfill
    migration.upgrade()
    rows = dict(
        conn.execute(text("SELECT username, email_verified_at FROM users WHERE username LIKE 'mg_%'")).all()
    )
    assert rows["mg_google"] is not None
    assert rows["mg_google_noemail"] is None
    assert rows["mg_local"] is None


def test_me_returns_own_name_and_mobile(client, db_session):
    u = _user("nm_me", full_name="Asha Rao", mobile="9876543210")
    db_session.add(u)
    db_session.flush()
    token = create_access_token(u.username, {"uid": u.id, "tv": 0})
    body = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}).json()
    assert body["full_name"] == "Asha Rao"
    assert body["mobile"] == "9876543210"
