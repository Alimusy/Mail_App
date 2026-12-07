from datetime import timedelta

from core.db import Address, Sale, make_session_factory, utcnow
from core.sales import clean_phone, find_accounts, last_sale_for, parse_price, record_sale, totals


def setup():
    s = make_session_factory("sqlite://")()
    a = Address(email="fc26abcd@moskiventures.org", psn_id="KingTobi")
    b = Address(email="gta5wxyz@moskiventures.org")
    s.add_all([a, b]); s.commit()
    return s, a, b


def test_parse_price_and_phone():
    assert parse_price("₦12,500") == 12500 and parse_price("") == 0 and parse_price(8000) == 8000
    assert clean_phone("0803 123 4567") == "08031234567" and clean_phone("+234-803") == "+234803"


def test_record_and_totals():
    s, a, b = setup()
    record_sale(s, a, ["FC 26"], "Tobi", "0803 111 2222", 15000)
    record_sale(s, b, ["GTA V"], "Ada", "", 9000, when=utcnow() - timedelta(days=10))
    s.commit()
    assert totals(s, utcnow() - timedelta(days=1)) == (1, 15000)
    assert totals(s, utcnow() - timedelta(days=30)) == (2, 24000)
    assert last_sale_for(s, [a.id])[a.id].customer == "Tobi"


def test_find_by_email_online_id_customer_and_phone():
    s, a, b = setup()
    record_sale(s, b, ["GTA V"], "Adaeze Okafor", "08031234567", 9000); s.commit()
    assert [x.id for x in find_accounts(s, "fc26ab")] == [a.id]
    assert [x.id for x in find_accounts(s, "kingtobi")] == [a.id]
    assert [x.id for x in find_accounts(s, "adaeze")] == [b.id]
    assert [x.id for x in find_accounts(s, "0803 123")] == [b.id]
    assert find_accounts(s, "a") == []


def test_sale_survives_account_deletion():
    s, a, _ = setup()
    record_sale(s, a, ["FC 26"], "Tobi", "", 1000); s.commit()
    s.query(Sale).filter_by(address_id=a.id).update({Sale.address_id: None}); s.delete(a); s.commit()
    assert s.query(Sale).one().email == "fc26abcd@moskiventures.org"
