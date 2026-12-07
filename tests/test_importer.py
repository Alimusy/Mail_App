from datetime import timedelta

from core.accounts import Vault, new_key
from core.db import Address, Sale, make_session_factory, utcnow
from core.games import games_by_account
from core.importer import TEMPLATE, import_rows, read_csv
from core.lifecycle import advance


def test_template_imports_cleanly():
    s, v = make_session_factory("sqlite://")(), Vault(new_key())
    rows = read_csv(TEMPLATE, set())
    assert [r["errors"] for r in rows] == [[], []]
    assert import_rows(s, v, rows) == 2
    a = s.query(Address).filter_by(email="fc26abcd@moskiventures.org").one()
    assert a.status == "available" and a.account_created_at and v.unlock(a.password_enc) == "Pass1234word"
    assert v.unlock(a.totp_enc) == "JBSWY3DPEHPK3PXP" and a.psn_id == "KingTobi"
    assert games_by_account(s)[a.id] == ["EA FC 26", "GTA V"]
    b = s.query(Address).filter_by(email="gta5wxyz@gmail.com").one()
    assert b.status == "delivered" and b.delivered_at.date().isoformat() == "2026-09-15"
    sale = s.query(Sale).one()
    assert (sale.customer, sale.price, sale.phone) == ("Ada", 15000, "08031234567")


def test_errors_are_reported_and_bad_rows_skipped():
    s, v = make_session_factory("sqlite://")(), Vault(new_key())
    s.add(Address(email="dup@x.org")); s.commit()
    text = ("Email,Password,Two Step Key,Games,Status,Sold On\n"
            "dup@x.org,p,,,ready,\n"
            "not-an-email,p,,,ready,\n"
            "a@x.org,p,nonsense,,ready,\n"
            "b@x.org,p,,,lost,\n"
            "c@x.org,p,,,sold,31/31/2026\n"
            "d@x.org,p,,FC 26|eFootball,deactivate,01/03/2026\n"
            "d@x.org,p,,,ready,\n"
            ",,,,,\n")
    rows = read_csv(text, {"dup@x.org"})
    errs = [r["errors"] for r in rows]
    assert errs[0] == ["already in the app"] and "not valid" in errs[1][0] and "2 step" in errs[2][0]
    assert "not understood" in errs[3][0] and "date" in errs[4][0]
    assert errs[5] == [] and errs[6] == ["already in the app"]   # same email twice in the file
    assert len(rows) == 7                                          # empty line ignored
    assert import_rows(s, v, rows) == 1
    d = s.query(Address).filter_by(email="d@x.org").one()
    assert d.status == "pending_deactivation"


def test_old_sale_moves_to_deactivate_when_six_months_are_up():
    s, v = make_session_factory("sqlite://")(), Vault(new_key())
    old = (utcnow() - timedelta(days=200)).strftime("%Y-%m-%d")
    import_rows(s, v, read_csv(f"email,status,sold_on\nold@x.org,sold,{old}\n", set()))
    assert advance(s) == 1
    assert s.query(Address).filter_by(email="old@x.org").one().status == "pending_deactivation"


def test_due_date_from_whatsapp_sets_the_dates():
    from datetime import datetime, timezone
    from core.importer import add_account, check_row
    s, v = make_session_factory("sqlite://")(), Vault(new_key())
    row = check_row({"email": "due@x.org", "status": "deactivate"}, set())
    row["due_at"] = datetime(2026, 12, 7, 15, 41, tzinfo=timezone.utc)
    a = add_account(s, v, row, 6); s.commit()
    assert a.status == "pending_deactivation"
    assert a.cool_until.strftime("%Y-%m-%d") == "2026-12-07" and a.delivered_at.strftime("%Y-%m-%d") == "2026-06-07"
