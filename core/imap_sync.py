import imaplib
import re

from .db import Address, Message, get_meta, set_meta
from .parse import parse_message

FIRST_SYNC_CAP = 500  # on the very first run, read only the newest messages
BATCH_CAP = 300       # per folder per sync, so one click never runs too long


def _uidvalidity(conn) -> str:
    typ, data = conn.response("UIDVALIDITY")
    return (data[0] or b"").decode() if data and data[0] else ""


def _sync_folder(conn, s, folder, domain, mailbox, lock=None) -> int:
    typ, _ = conn.select(f'"{folder}"', readonly=True)
    if typ != "OK":
        return 0  # folder does not exist on this server

    validity = _uidvalidity(conn)
    vkey, lkey = f"uidvalidity:{folder}", f"lastuid:{folder}"
    if get_meta(s, vkey) != validity:  # server renumbered the folder, start over
        set_meta(s, vkey, validity)
        set_meta(s, lkey, "0")
    last = int(get_meta(s, lkey, "0") or 0)

    typ, data = conn.uid("search", None, f"UID {last + 1}:*")
    if typ != "OK":
        return 0
    found = [int(u) for u in (data[0] or b"").split()]
    if last and found and max(found) < last:
        # The mailbox was replaced (for example a new plan) and numbers restarted lower, while the
        # server kept the same UIDVALIDITY. Start this folder again so nothing new is skipped.
        set_meta(s, lkey, "0")
        last = 0
        typ, data = conn.uid("search", None, "UID 1:*")
        found = [int(u) for u in (data[0] or b"").split()] if typ == "OK" else []
    uids = sorted(u for u in found if u > last)
    if not uids:
        return 0
    if last == 0 and len(uids) > FIRST_SYNC_CAP:
        uids = uids[-FIRST_SYNC_CAP:]
    uids = uids[:BATCH_CAP]

    stored = 0
    for uid in uids:
        typ, msg_data = conn.uid("fetch", str(uid), "(BODY.PEEK[])")  # PEEK: leaves it unread
        raw = None
        if typ == "OK":
            for part in msg_data:
                if isinstance(part, tuple):
                    raw = part[1]
                    break
        if raw:
            p = parse_message(raw, domain, mailbox)
            key = p["message_id"] or f"{folder}:{validity}:{uid}"
            exists = s.query(Message.id).filter(Message.msgkey == key).first()
            if not exists:
                if p["to"] != mailbox.lower() and not s.query(Address.id).filter(Address.email == p["to"]).first():
                    s.add(Address(email=p["to"]))  # mail to an address we never generated
                s.add(Message(msgkey=key[:400], folder=folder, to_addr=p["to"],
                              from_addr=p["from"], subject=p["subject"], text=(lock or (lambda t: t))(p["text"]),
                              code=p["code"], received_at=p["date"]))
                stored += 1
        set_meta(s, lkey, str(uid))
        s.commit()
    return stored


def sync(s, host, user, password, domain, folders=("INBOX",), port=993, conn_factory=None, lock=None) -> int:
    """Pull new mail from the mailbox into the database. Returns how many were stored."""
    conn = (conn_factory or imaplib.IMAP4_SSL)(host, port)
    total = 0
    try:
        conn.login(user, password)
        for folder in folders:
            folder = folder.strip()
            if folder:
                total += _sync_folder(conn, s, folder, domain, user, lock)
    finally:
        try:
            conn.logout()
        except Exception:
            pass
    return total
