import re
from email.message import EmailMessage

from core.db import Address, Message, make_session_factory
from core.gen import generate
from core.imap_sync import sync
from core.parse import find_code, parse_message

DOMAIN, BOX = "moskiventures.org", "inbox@moskiventures.org"


def raw(to_header=None, extra=None, subject="Verify your email", body="Your verification code is 482913.", mid="<a1@sony.com>"):
    m = EmailMessage()
    m["From"] = "PlayStation <noreply@sony.com>"
    m["Subject"] = subject
    m["Message-ID"] = mid
    m["Date"] = "Wed, 02 Dec 2026 19:00:00 +0000"
    if to_header:
        m["To"] = to_header
    for k, v in (extra or {}).items():
        m[k] = v
    m.set_content(body)
    return m.as_bytes()


def test_find_code():
    assert find_code("Your code is 123456") == "123456"
    assert find_code("order 12345678 on 20261202") == ""


def test_recipient_from_to_header():
    p = parse_message(raw("fc26abc@moskiventures.org"), DOMAIN, BOX)
    assert p["to"] == "fc26abc@moskiventures.org" and p["code"] == "482913"


def test_recipient_from_delivered_to_when_to_is_missing():
    p = parse_message(raw(None, {"X-Original-To": "x9@moskiventures.org", "Delivered-To": BOX}), DOMAIN, BOX)
    assert p["to"] == "x9@moskiventures.org"


def test_recipient_from_received_header():
    p = parse_message(raw("undisclosed-recipients:;", {"Received": "from mx by host for <hidden1@moskiventures.org>; Wed, 02 Dec 2026"}), DOMAIN, BOX)
    assert p["to"] == "hidden1@moskiventures.org"


def test_falls_back_to_mailbox():
    p = parse_message(raw("someone@gmail.com"), DOMAIN, BOX)
    assert p["to"] == BOX


def test_generate_unique_and_valid():
    S = make_session_factory("sqlite://")()
    made = generate(S, 400, DOMAIN, "FC-26!", "FC26", 8)
    assert len(made) == len(set(made)) == 400
    assert all(re.fullmatch(r"fc26[a-z2-9]{8}@moskiventures\.org", e) for e in made)
    assert S.query(Address).count() == 400


class FakeIMAP:
    mailboxes = {}

    def __init__(self, host, port):
        self.folder = None

    def login(self, u, p):
        assert (u, p) == (BOX, "pw")

    def select(self, name, readonly=False):
        name = name.strip('"')
        if name not in self.mailboxes:
            return "NO", []
        self.folder = name
        return "OK", [b"1"]

    def response(self, code):
        return code, [b"777"]

    def uid(self, cmd, _, arg):
        box = self.mailboxes[self.folder]
        if cmd == "search":
            start = int(re.match(r"UID (\d+):", arg).group(1))
            ids = [u for u in box if u >= start] or [max(box)]  # real servers return the last one
            return "OK", [" ".join(map(str, ids)).encode()]
        uid = int(_)  # for fetch, the second parameter is the uid
        return "OK", [(b"1 (BODY[] {1}", box[uid]), b")"]

    def logout(self):
        pass


def test_sync_end_to_end_and_incremental():
    S = make_session_factory("sqlite://")()
    FakeIMAP.mailboxes = {
        "INBOX": {1: raw("a1@moskiventures.org", mid="<m1>"), 2: raw("b2@moskiventures.org", mid="<m2>", body="Security code: 111222")},
        "Spam": {1: raw("c3@moskiventures.org", mid="<m3>")},
    }
    n = sync(S, "h", BOX, "pw", DOMAIN, ("INBOX", "Spam", "Junk"), conn_factory=FakeIMAP)
    assert n == 3
    assert {m.to_addr: m.folder for m in S.query(Message)} == {"a1@moskiventures.org": "INBOX", "b2@moskiventures.org": "INBOX", "c3@moskiventures.org": "Spam"}
    assert S.query(Message).filter(Message.to_addr == "b2@moskiventures.org").one().code == "111222"
    assert S.query(Address).count() == 3  # unknown recipients are added automatically

    assert sync(S, "h", BOX, "pw", DOMAIN, ("INBOX", "Spam"), conn_factory=FakeIMAP) == 0  # nothing new
    FakeIMAP.mailboxes["INBOX"][3] = raw("d4@moskiventures.org", mid="<m4>")
    assert sync(S, "h", BOX, "pw", DOMAIN, ("INBOX", "Spam"), conn_factory=FakeIMAP) == 1
    assert S.query(Message).count() == 4


def test_postgres_urls_use_psycopg3(monkeypatch):
    import core.db as db
    seen = []
    monkeypatch.setattr(db, "create_engine", lambda url, **k: seen.append(url) or (_ for _ in ()).throw(RuntimeError("stop")))
    for u in ["postgres://u:p@h/d", "postgresql://u:p@h/d", "postgresql+psycopg2://u:p@h/d", "postgresql+psycopg://u:p@h/d"]:
        try:
            db.make_session_factory(u)
        except RuntimeError:
            pass
    assert seen == ["postgresql+psycopg://u:p@h/d"] * 4


def test_mail_to_the_mailbox_itself_is_not_an_address():
    S = make_session_factory("sqlite://")()
    FakeIMAP.mailboxes = {"INBOX": {1: raw(BOX, mid="<self>")}}
    assert sync(S, "h", BOX, "pw", DOMAIN, ("INBOX",), conn_factory=FakeIMAP) == 1
    assert S.query(Address).count() == 0


def test_sync_restarts_when_mailbox_replaced_with_same_validity():
    from core.imap_sync import _sync_folder
    from core.db import set_meta, get_meta

    class FakeConn:
        def __init__(self, uids): self.uids = uids
        def select(self, *a, **k): return "OK", [b"1"]
        def response(self, name): return name, [b"777"]
        def uid(self, cmd, *args):
            if cmd == "search":
                rng = args[-1].split()[1]
                lo = int(rng.split(":")[0])
                hit = [u for u in self.uids if u >= lo] or [max(self.uids)]
                return "OK", [" ".join(map(str, hit)).encode()]
            raw = (b"From: Sony <noreply@sony.com>\r\nTo: abc@moskiventures.org\r\nSubject: Code\r\n"
                   b"Message-ID: <m" + args[0].encode() + b"@x>\r\n\r\nYour code is 123456\r\n")
            return "OK", [(b"1", raw)]

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from core.db import Base
    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        set_meta(s, "uidvalidity:INBOX", "777"); set_meta(s, "lastuid:INBOX", "950"); s.commit()
        n = _sync_folder(FakeConn([1, 2]), s, "INBOX", "moskiventures.org", "inbox@moskiventures.org")
        assert n == 2 and get_meta(s, "lastuid:INBOX") == "2"
