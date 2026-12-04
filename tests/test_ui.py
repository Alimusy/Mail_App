import os, tempfile
from datetime import datetime, timezone

from streamlit.testing.v1 import AppTest

from core.accounts import new_key

APP = os.path.join(os.path.dirname(__file__), "..", "app.py")


def make():
    d = tempfile.mkdtemp()
    os.environ.update(APP_PASSWORD="pw", DATABASE_URL=f"sqlite:///{d}/t.db", MAIL_DOMAIN="moskiventures.org",
                      SECRET_KEY=new_key())
    os.environ.pop("IMAP_PASSWORD", None)
    return AppTest.from_file(APP, default_timeout=30)


def db():
    from core.db import make_session_factory
    return make_session_factory(os.environ["DATABASE_URL"])()


def count(status, set_up=None):
    from core.db import Address
    s = db()
    try:
        q = s.query(Address).filter(Address.status == status)
        if set_up is True:
            q = q.filter(Address.account_created_at.isnot(None))
        return q.count()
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
    assert count("available") == 50 and count("available", set_up=True) == 0

    # set up one account with a real 2 step key
    key_box = [t for t in at.text_input if t.key and t.key.startswith("totp_")][0]
    key_box.set_value("JBSW Y3DP EHPK 3PXP JBSW Y3DP EHPK 3PXP"); at.run()
    assert not at.exception, at.exception
    btn(at, "Save account").click(); at.run()
    assert not at.exception, at.exception
    assert count("available", set_up=True) == 1

    from core.accounts import Vault
    from core.db import Address
    s = db(); a = s.query(Address).filter(Address.account_created_at.isnot(None)).one()
    v = Vault(os.environ["SECRET_KEY"])
    pw, key = v.unlock(a.password_enc), v.unlock(a.totp_enc)
    assert len(pw) == 14 and key == "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP" and pw not in a.password_enc
    s.close()

    btn(at, "Mark delivered").click(); at.run()
    assert not at.exception, at.exception
    assert count("delivered") == 1 and count("available", set_up=True) == 0

    # pretend delivery was months ago: it should move to pending deactivation
    from core.lifecycle import set_status
    s = db(); a = s.query(Address).filter(Address.status == "delivered").one()
    set_status(a, "cooling", 6, delivered_on=datetime(2026, 5, 1, tzinfo=timezone.utc)); s.commit(); s.close()
    at.run()
    assert not at.exception, at.exception
    assert count("pending_deactivation") == 1

    btn(at, "Done").click(); at.run()
    assert not at.exception, at.exception
    assert count("available", set_up=True) == 1 and count("pending_deactivation") == 0


def test_without_secret_key_shows_setup_notice():
    at = make()
    os.environ.pop("SECRET_KEY")
    at.run()
    at.text_input[0].set_value("pw"); btn(at, "Sign in").click(); at.run()
    assert not at.exception, at.exception
    assert any("SECRET_KEY" in w.value for w in at.warning)


def test_lockout_after_five_wrong_passwords():
    at = make().run()
    for _ in range(5):
        at.text_input[0].set_value("bad"); btn(at, "Sign in").click(); at.run()
    assert any("locked" in e.value for e in at.error)
    at.text_input[0].set_value("pw"); btn(at, "Sign in").click(); at.run()
    assert not ("ok" in at.session_state and at.session_state["ok"])
    assert any("Too many" in e.value for e in at.error)


def test_backup_can_be_prepared():
    at = make().run()
    at.text_input[0].set_value("pw"); btn(at, "Sign in").click(); at.run()
    btn(at, "Generate addresses").click(); at.run()
    [t for t in at.text_input if t.key == "bk_pw"][0].set_value("a long backup password"); at.run()
    btn(at, "Prepare backup").click(); at.run()
    assert not at.exception, at.exception
    assert at.session_state["bk_file"].startswith(b'{"app": "moski-mail"')
