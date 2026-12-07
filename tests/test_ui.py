import os, tempfile
from datetime import datetime, timezone

from streamlit.testing.v1 import AppTest

from core.accounts import new_key

APP = os.path.join(os.path.dirname(__file__), "..", "app.py")


def make():
    d = tempfile.mkdtemp()
    os.environ.update(APP_PASSWORD="pw", DATABASE_URL=f"sqlite:///{d}/t.db", MAIL_DOMAIN="moskiventures.org",
                      SECRET_KEY=new_key(), EAGER_TABS="1")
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


def _seed_ready(emails_games):
    from core.accounts import Vault
    from core.db import Address, utcnow
    from core.games import set_games
    s = db(); v = Vault(os.environ["SECRET_KEY"])
    for email, games in emails_games:
        a = Address(email=email, status="available", account_created_at=utcnow(), password_enc=v.lock("Pw12345678"))
        s.add(a); s.flush(); set_games(s, a, games)
    s.commit(); s.close()


def test_sell_by_games_and_open_folders():
    at = make().run()
    at.text_input[0].set_value("pw"); btn(at, "Sign in").click(); at.run()
    _seed_ready([("one@moskiventures.org", ["FC 26"]),
                 ("both@moskiventures.org", ["FC 26", "GTA V"]),
                 ("three@moskiventures.org", ["FC 26", "GTA V", "Spider-Man 2"])])
    at.run()
    at.multiselect(key="sell_games").set_value(["FC 26", "GTA V"]); at.run()
    shown = [c.value for c in at.code]
    assert "both@moskiventures.org" in shown or "three@moskiventures.org" in shown
    at.toggle(key="sell_exact").set_value(True); at.run()
    assert "both@moskiventures.org" in [c.value for c in at.code]
    assert not at.exception, at.exception

    # open the first bundle folder, then a single game folder
    [b for b in at.button if b.label == "Open"][0].click(); at.run()
    assert not at.exception, at.exception
    assert any(b.label == "All folders" for b in at.button)
    btn(at, "All folders").click(); at.run()
    at.segmented_control(key="games_view").set_value("Single games"); at.run()
    [b for b in at.button if b.label == "Open"][0].click(); at.run()
    assert not at.exception, at.exception


def test_changed_secret_key_shows_a_warning():
    at = make().run()
    at.text_input[0].set_value("pw"); btn(at, "Sign in").click(); at.run()
    _seed_ready([("k@moskiventures.org", [])])
    os.environ["SECRET_KEY"] = new_key()  # someone swapped the key
    at.session_state["key_check"] = None
    del at.session_state["key_check"]
    at.run()
    assert any("cannot be opened" in e.value for e in at.error)


def test_deliver_with_customer_then_find_and_sales_tab():
    at = make().run()
    at.text_input[0].set_value("pw"); btn(at, "Sign in").click(); at.run()
    _seed_ready([("sellme@moskiventures.org", ["FC 26"])])
    at.run()
    at.text_input(key=[t.key for t in at.text_input if t.key and t.key.startswith("cust_today_")][0]).set_value("Tobi")
    at.text_input(key=[t.key for t in at.text_input if t.key and t.key.startswith("phone_today_")][0]).set_value("0803 555 1234")
    at.text_input(key=[t.key for t in at.text_input if t.key and t.key.startswith("price_today_")][0]).set_value("₦15,000")
    at.run()
    [b for b in at.button if b.key and b.key.startswith("deliver_today_")][0].click(); at.run()
    assert not at.exception, at.exception
    from core.db import Sale
    s = db(); x = s.query(Sale).one(); s.close()
    assert (x.customer, x.phone, x.price, x.games) == ("Tobi", "08035551234", 15000, "FC 26")
    assert count("delivered") == 1

    at.text_input(key="quick_find").set_value("555 12"); at.run()
    assert not at.exception, at.exception
    assert any("sellme@moskiventures.org" in ex.label for ex in at.expander)


def test_phone_layout_runs_everywhere():
    at = make().run()
    at.text_input[0].set_value("pw"); btn(at, "Sign in").click(); at.run()
    _seed_ready([("p1@moskiventures.org", ["FC 26"]), ("p2@moskiventures.org", ["FC 26", "GTA V"])])
    at.session_state["layout_pref"] = "Phone"
    at.run()
    assert not at.exception, at.exception
    assert any(b.label == "Check mail" for b in at.button)          # phone top bar
    assert not any(b.label == "Save changes" and b.key is None for b in at.button)  # no wide accounts table
    [b for b in at.button if b.key and b.key.startswith("deliver_today_")][0].click(); at.run()
    assert not at.exception, at.exception
    [sb for sb in at.selectbox if sb.label == "Open an account"][0].set_value("p1@moskiventures.org"); at.run()
    assert not at.exception, at.exception
    [b for b in at.button if b.label == "Open"][0].click(); at.run()
    assert not at.exception, at.exception



def test_only_the_open_tab_is_built():
    at = make()
    os.environ["EAGER_TABS"] = "0"
    at.run()
    at.text_input[0].set_value("pw"); btn(at, "Sign in").click(); at.run()
    assert not at.exception, at.exception
    labels = [b.label for b in at.button]
    assert "Generate addresses" not in labels   # Generate tab is closed, so not built
    assert not any(t.key == "bk_pw" for t in at.text_input)  # nor Backup


def test_add_one_existing_sold_account():
    at = make().run()
    at.text_input[0].set_value("pw"); btn(at, "Sign in").click(); at.run()
    at.segmented_control(key="add_mode").set_value("Add one existing account"); at.run()
    form_inputs = {t.label: t for t in at.text_input}
    form_inputs["Email"].set_value("old.account@gmail.com")
    form_inputs["Password"].set_value("OldPass123")
    form_inputs["Customer"].set_value("Musa")
    form_inputs["Price (₦)"].set_value("12000")
    [r for r in at.radio if r.label == "Right now it is"][0].set_value("Sold")
    from datetime import date
    [d for d in at.date_input if d.label == "Date it was sold"][0].set_value(date(2026, 3, 1))
    btn(at, "Add account").click(); at.run()
    assert not at.exception, at.exception
    from core.db import Address, Sale
    s = db()
    a = s.query(Address).filter_by(email="old.account@gmail.com").one()
    assert a.status == "pending_deactivation"   # sold in March, so 6 months are already up
    assert s.query(Sale).one().customer == "Musa"
    s.close()


def test_whatsapp_paste_import_with_screenshot():
    import pytest
    from core.ocr import available
    if not available():
        pytest.skip("text reader not installed")
    at = make().run()
    at.text_input[0].set_value("pw"); btn(at, "Sign in").click(); at.run()
    at.segmented_control(key="add_mode").set_value("From WhatsApp"); at.run()
    at.radio(key="wa_src").set_value("Paste messages and add screenshots"); at.run()
    at.text_area(key="wa_txt_0").set_value("wa1@imalias.com gwmk11 Secret123\nwa2@imalias.com FC 26 Other456"); at.run()
    # the uploader cannot be driven here, so load the screenshot the same way the button does
    from core.whatsapp import read_pasted
    img = open(os.path.join(os.path.dirname(__file__), "fixtures", "fake_backup_codes.png"), "rb").read()
    rows, images = read_pasted("wa1@imalias.com gwmk11 Secret123\nwa2@imalias.com FC 26 Other456", [img])
    at.session_state["wa"] = {"rows": rows, "images": images, "ocr": {}}
    at.run()
    assert not at.exception, at.exception
    from core.shorthand import save
    s = db(); save(s, {"gw": "God of War", "mk11": "Mortal Kombat 11", "fc26": "FC 26"}); s.close()
    at.run()
    btn(at, "Read 1 screenshot").click(); at.run()
    assert not at.exception, at.exception
    btn(at, "Import 2 account").click(); at.run()
    assert not at.exception, at.exception
    from core.accounts import Vault
    from core.codes import counts, next_code
    from core.db import Address
    from core.games import games_by_account
    s = db(); v = Vault(os.environ["SECRET_KEY"])
    a1 = s.query(Address).filter_by(email="wa1@imalias.com").one()
    a2 = s.query(Address).filter_by(email="wa2@imalias.com").one()
    assert games_by_account(s)[a1.id] == ["God of War", "Mortal Kombat 11"]
    assert v.unlock(a1.password_enc) == "Secret123" and counts(s, [a1.id])[a1.id] == (10, 10)
    assert next_code(s, v, a1.id)[1] == "Tq7mRb"
    assert counts(s, [a2.id]) == {} and a2.status == "pending_deactivation"  # WhatsApp accounts arrive due
    s.close()


def test_mark_all_done_and_running_low_list():
    from core.accounts import Vault
    from core.codes import mark_used, next_code, set_codes
    from core.db import Address, utcnow
    at = make().run()
    at.text_input[0].set_value("pw"); btn(at, "Sign in").click(); at.run()
    s = db(); v = Vault(os.environ["SECRET_KEY"])
    for i in range(3):
        s.add(Address(email=f"due{i}@x.org", status="pending_deactivation", account_created_at=utcnow(),
                      delivered_at=utcnow(), cool_until=utcnow()))
    low = Address(email="low@x.org", status="available", account_created_at=utcnow()); s.add(low); s.flush()
    set_codes(s, v, low, ["AAA111", "BBB222"]); s.commit()
    s.close()
    at.run()
    assert not at.exception, at.exception
    at.checkbox(key="deact_all_ok").check(); at.run()
    at.button(key="deact_all").click(); at.run()
    assert not at.exception, at.exception
    assert count("pending_deactivation") == 0 and count("available") == 4
    at.text_input(key="quick_find").set_value("low@x.org"); at.run()
    assert not at.exception, at.exception
    assert any(ex.label == "Switch to Authenticator" for ex in at.expander)
