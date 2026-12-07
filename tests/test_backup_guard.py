import pytest

from core.accounts import Vault, new_key
from core.backup import BackupError, make_backup, read_backup, restore
from core.db import Address, make_session_factory, utcnow
from core.guard import MAX_TRIES, WINDOW, clear, locked_for, record_failure


def session():
    return make_session_factory("sqlite://")()


def seed(s, v):
    a = Address(email="a@x.org", label="FC", status="delivered", psn_id="Gamer1",
                password_enc=v.lock("Pass1234"), totp_enc=v.lock("JBSWY3DPEHPK3PXP"),
                account_created_at=utcnow(), delivered_at=utcnow(), cool_until=utcnow())
    s.add_all([a, Address(email="b@x.org")]); s.commit()


def test_backup_restores_into_new_database_with_a_new_key():
    v1, s1 = Vault(new_key()), session(); seed(s1, v1)
    blob = make_backup(s1, v1, "long backup pw")
    assert b"Pass1234" not in blob and b"a@x.org" not in blob  # nothing readable without the password
    v2, s2 = Vault(new_key()), session()
    assert restore(s2, v2, read_backup(blob, "long backup pw")) == (2, 0, 0)
    a = s2.query(Address).filter_by(email="a@x.org").one()
    assert v2.unlock(a.password_enc) == "Pass1234" and v2.unlock(a.totp_enc) == "JBSWY3DPEHPK3PXP"
    assert a.status == "delivered" and a.psn_id == "Gamer1" and a.cool_until is not None


def test_wrong_password_short_password_and_bad_file():
    v, s = Vault(new_key()), session(); seed(s, v)
    blob = make_backup(s, v, "long backup pw")
    with pytest.raises(BackupError, match="Wrong"):
        read_backup(blob, "nope nope nope")
    with pytest.raises(BackupError, match="at least"):
        make_backup(s, v, "short")
    with pytest.raises(BackupError, match="not a Moski"):
        read_backup(b"hello", "long backup pw")


def test_restore_skips_or_overwrites_existing():
    v, s = Vault(new_key()), session(); seed(s, v)
    data = read_backup(make_backup(s, v, "long backup pw"), "long backup pw")
    s.query(Address).filter_by(email="a@x.org").one().note = "changed"; s.commit()
    assert restore(s, v, data) == (0, 0, 2)
    assert s.query(Address).filter_by(email="a@x.org").one().note == "changed"
    assert restore(s, v, data, overwrite=True) == (0, 2, 0)
    assert s.query(Address).filter_by(email="a@x.org").one().note == ""


def test_lockout():
    s = session()
    for i in range(MAX_TRIES - 1):
        record_failure(s, "1.2.3.4", now=1000 + i)
    assert locked_for(s, "1.2.3.4", now=1010) == 0
    assert record_failure(s, "1.2.3.4", now=1010) == 0
    assert locked_for(s, "1.2.3.4", now=1011) > 0
    assert locked_for(s, "5.6.7.8", now=1011) == 0          # another place is not affected
    assert locked_for(s, "1.2.3.4", now=1000 + WINDOW + 11) == 0  # unlocks after the window
    record_failure(s, "9.9.9.9", now=1); clear(s, "9.9.9.9")
    assert locked_for(s, "9.9.9.9", now=2) == 0


def test_total_limit_catches_changing_addresses():
    from core.guard import MAX_TOTAL
    s = session()
    for i in range(MAX_TOTAL):
        record_failure(s, f"10.0.0.{i}", now=2000 + i)
    assert locked_for(s, "fresh.address", now=2000 + MAX_TOTAL) > 0


def test_backup_keeps_games():
    from core.games import games_by_account, set_games
    v1, s1 = Vault(new_key()), session(); seed(s1, v1)
    set_games(s1, s1.query(Address).filter_by(email="a@x.org").one(), ["FC 26", "GTA V"]); s1.commit()
    blob = make_backup(s1, v1, "long backup pw")
    v2, s2 = Vault(new_key()), session()
    restore(s2, v2, read_backup(blob, "long backup pw"))
    a = s2.query(Address).filter_by(email="a@x.org").one()
    assert games_by_account(s2)[a.id] == ["FC 26", "GTA V"]


def test_backup_keeps_sales_without_duplicates():
    from core.db import Sale
    from core.sales import record_sale
    v1, s1 = Vault(new_key()), session(); seed(s1, v1)
    record_sale(s1, s1.query(Address).filter_by(email="a@x.org").one(), ["FC 26"], "Tobi", "0803", 15000); s1.commit()
    blob = make_backup(s1, v1, "long backup pw")
    v2, s2 = Vault(new_key()), session()
    data = read_backup(blob, "long backup pw")
    restore(s2, v2, data); restore(s2, v2, data)  # twice: no duplicate sales
    x = s2.query(Sale).one()
    assert (x.customer, x.price, x.address_id) == ("Tobi", 15000, s2.query(Address).filter_by(email="a@x.org").one().id)


def test_backup_keeps_backup_codes_and_game_shorthand():
    from core.codes import all_codes, mark_used, next_code, set_codes
    from core.shorthand import load, save
    v1, s1 = Vault(new_key()), session(); seed(s1, v1)
    a = s1.query(Address).filter_by(email="a@x.org").one()
    set_codes(s1, v1, a, ["AAA111", "BBB222"]); s1.commit()
    bc, _ = next_code(s1, v1, a.id); mark_used(s1, bc); s1.commit()
    save(s1, {"gw": "God of War"})
    blob = make_backup(s1, v1, "long backup pw")
    v2, s2 = Vault(new_key()), session()
    restore(s2, v2, read_backup(blob, "long backup pw"))
    a2 = s2.query(Address).filter_by(email="a@x.org").one()
    codes = all_codes(s2, v2, a2.id)
    assert [c["code"] for c in codes] == ["AAA111", "BBB222"] and codes[0]["used_at"] and not codes[1]["used_at"]
    assert load(s2) == {"gw": "God of War"}
