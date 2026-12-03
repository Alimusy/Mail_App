from datetime import datetime, timedelta, timezone

from core.db import Address, make_session_factory
from core.lifecycle import add_months, advance, backfill, days_left, progress, set_status

T0 = datetime(2026, 8, 31, 12, tzinfo=timezone.utc)


def session():
    return make_session_factory("sqlite://")()


def test_add_months_clamps_day():
    assert add_months(T0, 6) == datetime(2027, 2, 28, 12, tzinfo=timezone.utc)
    assert add_months(datetime(2026, 12, 3, tzinfo=timezone.utc), 6).month == 6


def test_full_cycle():
    s = session()
    a = Address(email="a@x.org", status="available"); s.add(a); s.commit()
    set_status(a, "delivered", 6, now=T0); s.commit()
    assert a.cool_until.replace(tzinfo=timezone.utc) == add_months(T0, 6)
    assert advance(s, now=T0 + timedelta(days=100)) == 0 and a.status == "delivered"
    assert 0.5 < progress(a, now=T0 + timedelta(days=100)) < 0.6
    assert advance(s, now=add_months(T0, 6) + timedelta(minutes=1)) == 1
    assert a.status == "pending_deactivation"
    set_status(a, "available", 6, now=T0); s.commit()
    assert a.cool_until is None and a.delivered_at is None


def test_switching_delivered_to_cooling_keeps_start_date():
    s = session()
    a = Address(email="b@x.org"); s.add(a); s.commit()
    set_status(a, "delivered", 6, now=T0)
    set_status(a, "cooling", 6, now=T0 + timedelta(days=30))
    assert a.delivered_at == T0


def test_backdated_delivery_goes_straight_to_pending():
    s = session()
    a = Address(email="c@x.org"); s.add(a); s.commit()
    set_status(a, "delivered", 6, delivered_on=datetime(2026, 1, 1, tzinfo=timezone.utc)); s.commit()
    assert advance(s) == 1 and a.status == "pending_deactivation"


def test_backfill_old_rows():
    s = session()
    s.add(Address(email="d@x.org", status="delivered", status_changed_at=T0)); s.commit()
    assert backfill(s, 6) == 1
    a = s.query(Address).one()
    assert days_left(a, now=T0) in (180, 181)


def test_old_database_gets_new_columns(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE addresses (id INTEGER PRIMARY KEY, email VARCHAR(255) UNIQUE NOT NULL, label VARCHAR(80), status VARCHAR(30), note TEXT, created_at DATETIME, status_changed_at DATETIME)")
    con.execute("INSERT INTO addresses (email, status) VALUES ('old@x.org', 'delivered')")
    con.commit(); con.close()
    s = make_session_factory(f"sqlite:///{path}")()
    assert backfill(s, 6) == 1  # columns were added and the old row now has a timer


def test_migrate_is_safe_to_run_again(tmp_path):
    from core.db import migrate
    f = make_session_factory(f"sqlite:///{tmp_path/'x.db'}")
    migrate(f.kw["bind"]); migrate(f.kw["bind"])  # no error when columns already exist
