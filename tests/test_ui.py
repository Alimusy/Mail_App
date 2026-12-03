import os, tempfile
from streamlit.testing.v1 import AppTest

APP = os.path.join(os.path.dirname(__file__), "..", "app.py")


def make():
    d = tempfile.mkdtemp()
    os.environ.update(APP_PASSWORD="pw", DATABASE_URL=f"sqlite:///{d}/t.db", MAIL_DOMAIN="moskiventures.org")
    os.environ.pop("IMAP_PASSWORD", None)
    return AppTest.from_file(APP, default_timeout=30)


def count(status):
    from core.db import Address, make_session_factory
    s = make_session_factory(os.environ["DATABASE_URL"])()
    try:
        return s.query(Address).filter(Address.status == status).count()
    finally:
        s.close()


def btn(at, text):
    return [b for b in at.button if text in b.label][0]


def test_full_flow():
    at = make().run()
    assert not at.exception
    at.text_input[0].set_value("wrong"); btn(at, "Sign in").click(); at.run()
    assert any("Wrong password" in e.value for e in at.error)
    at.text_input[0].set_value("pw"); btn(at, "Sign in").click(); at.run()
    assert not at.exception, at.exception

    btn(at, "Generate addresses").click(); at.run()
    assert not at.exception, at.exception
    assert any("addresses created" in s.value for s in at.success)
    assert count("available") == 50

    btn(at, "Mark delivered").click(); at.run()
    assert not at.exception, at.exception
    assert count("available") == 49 and count("delivered") == 1

    # Pretend that delivery was 7 months ago: the app should move it to pending deactivation.
    from datetime import datetime, timezone
    from core.db import Address, make_session_factory
    from core.lifecycle import set_status
    s = make_session_factory(os.environ["DATABASE_URL"])()
    a = s.query(Address).filter(Address.status == "delivered").one()
    set_status(a, "cooling", 6, delivered_on=datetime(2026, 5, 1, tzinfo=timezone.utc)); s.commit(); s.close()
    at.run()
    assert not at.exception, at.exception
    assert count("pending_deactivation") == 1

    btn(at, "Done").click(); at.run()
    assert not at.exception, at.exception
    assert count("available") == 50 and count("pending_deactivation") == 0
