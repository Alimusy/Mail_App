import os
import secrets
import time
from datetime import timezone
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st
from sqlalchemy import func

from core.db import STATUSES, Address, Message, get_meta, make_session_factory, set_meta, utcnow
from core.gen import generate
from core.imap_sync import sync

st.set_page_config(page_title="Mail Manager", page_icon="📬", layout="wide")
LAGOS = ZoneInfo("Africa/Lagos")


def cfg(key, default=""):
    if key in os.environ:
        return os.environ[key]
    try:
        return str(st.secrets[key])
    except Exception:
        return default


DOMAIN = cfg("MAIL_DOMAIN", "moskiventures.org")
IMAP_HOST = cfg("IMAP_HOST", "mail.privateemail.com")
IMAP_USER = cfg("IMAP_USER", "inbox@moskiventures.org")
IMAP_PASSWORD = cfg("IMAP_PASSWORD")
IMAP_FOLDERS = [f.strip() for f in cfg("IMAP_FOLDERS", "INBOX,Spam,Junk").split(",") if f.strip()]
APP_PASSWORD = cfg("APP_PASSWORD")
DATABASE_URL = cfg("DATABASE_URL", "sqlite:///mails.db")


@st.cache_resource
def factory():
    return make_session_factory(DATABASE_URL)


def local(dt):
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(LAGOS).strftime("%d %b %H:%M")


# ---------- sign in ----------

if not APP_PASSWORD:
    st.error("APP_PASSWORD is not set. Add it to the app secrets before using this app.")
    st.stop()

if not st.session_state.get("ok"):
    st.title("Mail Manager")
    pw = st.text_input("Password", type="password")
    if st.button("Sign in"):
        if secrets.compare_digest(pw.encode(), APP_PASSWORD.encode()):
            st.session_state.ok = True
            st.rerun()
        else:
            st.error("Wrong password.")
    st.stop()

S = factory()()


# ---------- mail sync ----------

def run_sync():
    if not IMAP_PASSWORD:
        return None, "IMAP_PASSWORD is not set, so the inbox cannot be read yet."
    try:
        n = sync(S, IMAP_HOST, IMAP_USER, IMAP_PASSWORD, DOMAIN, IMAP_FOLDERS)
        set_meta(S, "last_sync", str(time.time()))
        S.commit()
        return n, None
    except Exception as e:  # show the reason instead of crashing the page
        S.rollback()
        return None, f"Could not read the inbox: {e}"


last = float(get_meta(S, "last_sync", "0") or 0)
if IMAP_PASSWORD and time.time() - last > 90 and not st.session_state.get("synced_once"):
    with st.spinner("Checking for new mail"):
        n, err = run_sync()
    st.session_state.synced_once = True
    st.session_state.sync_msg = err or (f"{n} new message(s)" if n else None)

top = st.columns([6, 1.4, 1])
top[0].title("📬 Mail Manager")
if top[1].button("Check for new mail"):
    with st.spinner("Checking"):
        n, err = run_sync()
    st.session_state.sync_msg = err or f"{n} new message(s)"
if top[2].button("Sign out"):
    st.session_state.ok = False
    st.rerun()
if st.session_state.get("sync_msg"):
    st.caption(st.session_state.sync_msg)

tab_inbox, tab_addr, tab_gen = st.tabs(["All mail", "Addresses", "Generate"])

# ---------- all mail ----------

with tab_inbox:
    q = st.text_input("Search address, sender or subject", key="q_inbox").strip().lower()
    query = S.query(Message)
    if q:
        like = f"%{q}%"
        query = query.filter(Message.to_addr.like(like) | func.lower(Message.subject).like(like)
                             | func.lower(Message.from_addr).like(like))
    total = query.count()
    rows = query.order_by(Message.received_at.desc()).limit(60).all()
    st.caption(f"{total} messages. Showing the newest {len(rows)}.")
    if not rows:
        st.info("No mail yet. Send a test email to any address on your domain, then press Check for new mail.")
    for m in rows:
        head = f"{local(m.received_at)} · {m.to_addr} · {m.subject or '(no subject)'}"
        if m.code:
            head = f"🔑 {m.code} · " + head
        if m.folder.lower() not in ("inbox",):
            head += f"  [{m.folder}]"
        with st.expander(head):
            st.write(f"From: {m.from_addr}")
            if m.code:
                st.code(m.code, language=None)
            st.text(m.text[:5000])

# ---------- addresses ----------

with tab_addr:
    c1, c2, c3 = st.columns(3)
    f_status = c1.selectbox("Status", ["any"] + STATUSES)
    labels = [l for (l,) in S.query(Address.label).distinct().all() if l]
    f_label = c2.selectbox("Label", ["any"] + sorted(labels))
    f_q = c3.text_input("Search address").strip().lower()

    aq = S.query(Address)
    if f_status != "any":
        aq = aq.filter(Address.status == f_status)
    if f_label != "any":
        aq = aq.filter(Address.label == f_label)
    if f_q:
        aq = aq.filter(Address.email.like(f"%{f_q}%"))
    atotal = aq.count()
    addrs = aq.order_by(Address.id.desc()).limit(300).all()

    counts = dict(S.query(Message.to_addr, func.count()).group_by(Message.to_addr).all())
    summary = dict(S.query(Address.status, func.count()).group_by(Address.status).all())
    st.write("  ".join(f"**{summary.get(s, 0)}** {s.replace('_', ' ')}" for s in STATUSES))

    if addrs:
        df = pd.DataFrame([{"Address": a.email, "Label": a.label, "Status": a.status,
                            "Mails": counts.get(a.email, 0), "Note": a.note} for a in addrs])
        st.dataframe(df, use_container_width=True, hide_index=True)
        st.caption(f"{atotal} matching. Showing the newest {len(addrs)}.")

        with st.expander("Change status for several addresses"):
            picks = st.multiselect("Addresses", [a.email for a in addrs])
            new_status = st.selectbox("New status", STATUSES, key="bulk_status")
            if st.button("Apply to selected") and picks:
                S.query(Address).filter(Address.email.in_(picks)).update(
                    {Address.status: new_status, Address.status_changed_at: utcnow()},
                    synchronize_session=False)
                S.commit()
                st.rerun()

        pick = st.selectbox("Open one address", [""] + [a.email for a in addrs])
        if pick:
            a = S.query(Address).filter(Address.email == pick).one()
            e1, e2 = st.columns(2)
            st_new = e1.selectbox("Status", STATUSES, index=STATUSES.index(a.status), key="one_status")
            lab_new = e2.text_input("Label", value=a.label)
            note_new = st.text_area("Note", value=a.note)
            if st.button("Save"):
                if st_new != a.status:
                    a.status_changed_at = utcnow()
                a.status, a.label, a.note = st_new, lab_new.strip()[:80], note_new
                S.commit()
                st.success("Saved.")
            for m in S.query(Message).filter(Message.to_addr == pick).order_by(Message.received_at.desc()).limit(50):
                with st.expander(f"{'🔑 ' + m.code + ' · ' if m.code else ''}{local(m.received_at)} · {m.subject or '(no subject)'}"):
                    st.write(f"From: {m.from_addr}")
                    st.text(m.text[:5000])
    else:
        st.info("No addresses yet. Use the Generate tab.")

# ---------- generate ----------

with tab_gen:
    g1, g2 = st.columns(2)
    count = g1.number_input("How many", min_value=1, max_value=2000, value=50)
    length = g2.selectbox("Random part length", [8, 6], format_func=lambda n: f"{n} characters" + (" (safest)" if n == 8 else " (shorter)"))
    g3, g4 = st.columns(2)
    prefix = g3.text_input("Prefix (optional)", placeholder="fc26")
    label = g4.text_input("Game or area label", placeholder="EA FC 26")
    if st.button("Generate addresses", type="primary"):
        made = generate(S, count, DOMAIN, prefix, label, length)
        st.session_state.last_batch = made
        st.session_state.last_label = label
        st.rerun()  # reload so the Addresses tab shows the new batch
    batch = st.session_state.get("last_batch")
    if batch:
        st.success(f"{len(batch)} addresses created and saved.")
        st.code("\n".join(batch), language=None)
        csv = "email,label,status\n" + "\n".join(f"{e},{st.session_state.get('last_label', '')},available" for e in batch)
        st.download_button("Download CSV", csv, file_name="addresses.csv", mime="text/csv")
