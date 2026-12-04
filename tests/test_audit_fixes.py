import os
import time
from datetime import timedelta

import pyotp
from streamlit.testing.v1 import AppTest

from core.accounts import Vault, new_key
from core.db import (Address, Message, encrypt_old_messages, make_session_factory, other_tables,
                     purge_old_messages, utcnow)
from core.imap_sync import sync
from tests.test_core import BOX, DOMAIN, FakeIMAP, raw
from tests.test_ui import APP, btn, make


def test_sync_stores_email_text_encrypted():
    s, v = make_session_factory("sqlite://")(), Vault(new_key())
    FakeIMAP.mailboxes = {"INBOX": {1: raw("a1@moskiventures.org", mid="<e1>", body="Reset link https://x/secret")}}
    sync(s, "h", BOX, "pw", DOMAIN, ("INBOX",), conn_factory=FakeIMAP, lock=v.lock_text)
    m = s.query(Message).one()
    assert m.text.startswith("enc:") and "secret" not in m.text
    assert "secret" in v.unlock_text(m.text)
    assert m.code == ""  # the link has no 6 digit code


def test_old_copies_get_encrypted_and_expired_ones_removed():
    s, v = make_session_factory("sqlite://")(), Vault(new_key())
    s.add_all([Message(msgkey="a", to_addr="x@y", text="plain old", received_at=utcnow()),
               Message(msgkey="b", to_addr="x@y", text="very old", received_at=utcnow() - timedelta(days=40))])
    s.commit()
    assert encrypt_old_messages(s, v) == 2 and encrypt_old_messages(s, v) == 0
    assert all(m.text.startswith("enc:") for m in s.query(Message))
    assert purge_old_messages(s, 30) == 1 and s.query(Message).count() == 1
    assert purge_old_messages(s, 0) == 0


def test_unlock_text_leaves_plain_text_alone():
    v = Vault(new_key())
    assert v.unlock_text("hello") == "hello"
    assert "different SECRET_KEY" in Vault(new_key()).unlock_text(v.lock_text("x"))


def test_other_tables_detects_a_shared_database(tmp_path):
    import sqlite3
    path = tmp_path / "shared.db"
    sqlite3.connect(path).execute("CREATE TABLE runs (id INTEGER)").connection.commit()
    s = make_session_factory(f"sqlite:///{path}")()
    assert other_tables(s) == ["runs"]


def test_app_refuses_to_run_without_database_url():
    at = make()
    os.environ.pop("DATABASE_URL")
    at.run()
    assert any("DATABASE_URL is not set" in e.value for e in at.error)


def test_idle_sign_out():
    at = make().run()
    at.text_input[0].set_value("pw"); btn(at, "Sign in").click(); at.run()
    assert at.session_state["ok"]
    at.session_state["last_active"] = time.time() - 31 * 60
    at.run()
    assert not at.session_state["ok"]
    assert any("without activity" in i.value for i in at.info)


def test_delete_an_address():
    at = make().run()
    at.text_input[0].set_value("pw"); btn(at, "Sign in").click(); at.run()
    btn(at, "Generate addresses").click(); at.run()
    s = make_session_factory(os.environ["DATABASE_URL"])()
    email = s.query(Address).order_by(Address.id.desc()).first().email
    s.close()
    [sb for sb in at.selectbox if sb.label == "Open an account"][0].set_value(email); at.run()
    [c for c in at.checkbox if c.label.startswith("Yes, delete")][0].check(); at.run()
    [b for b in at.button if b.label == "Delete"][0].click(); at.run()
    assert not at.exception, at.exception
    s = make_session_factory(os.environ["DATABASE_URL"])()
    assert s.query(Address).filter_by(email=email).count() == 0 and s.query(Address).count() == 49
    s.close()
