import os
import secrets
import time
from datetime import datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st
from sqlalchemy import func

from core.db import (STATUSES, Address, Message, get_meta, make_session_factory,
                     migrate, set_meta, storage_info, utcnow)
from core.gen import generate
from core.imap_sync import sync
from core.lifecycle import COOLING, advance, aware, backfill, days_left, progress, set_status

st.set_page_config(page_title="Mail Manager", page_icon="📬", layout="wide")
LAGOS = ZoneInfo("Africa/Lagos")
NICE = {"available": "🟢 available", "delivered": "🔵 delivered", "cooling": "🔵 cooling",
        "pending_deactivation": "🟠 pending deactivation"}
FREE_DB_BYTES = 1024 ** 3  # Neon free plan: 1 GB per project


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
MONTHS = int(cfg("COOLDOWN_MONTHS", "6") or 6)


SCHEMA_VERSION = 2  # bump whenever columns are added, so a cached connection is rebuilt


@st.cache_resource
def _factory(url, version):
    return make_session_factory(url)


def factory():
    return _factory(DATABASE_URL, SCHEMA_VERSION)


@st.cache_resource
def _migrated(version):
    # Runs once per schema version even if the connection above was cached by older code.
    migrate(factory().kw["bind"])
    return True


def local(dt, fmt="%d %b %Y %H:%M"):
    if dt is None:
        return ""
    return aware(dt).astimezone(LAGOS).strftime(fmt)


def day(dt):
    return local(dt, "%d %b %Y")


# ---------- sign in ----------

if not APP_PASSWORD:
    st.error("APP_PASSWORD is not set. Add it to the app secrets before using this app.")
    st.stop()

if not st.session_state.get("ok"):
    st.title("📬 Mail Manager")
    with st.form("login"):
        pw = st.text_input("Password", type="password")
        if st.form_submit_button("Sign in", type="primary"):
            if secrets.compare_digest(pw.encode(), APP_PASSWORD.encode()):
                st.session_state.ok = True
                st.rerun()
            else:
                st.error("Wrong password.")
    st.stop()

_migrated(SCHEMA_VERSION)
S = factory()()

# Timer housekeeping on every load: give old delivered rows a timer, then
# move anything whose 6 months are up to pending deactivation.
if not st.session_state.get("backfilled"):
    backfill(S, MONTHS)
    st.session_state.backfilled = True
moved = advance(S)
if moved:
    st.toast(f"⏰ {moved} address(es) finished their {MONTHS} month cooldown and need deactivating.")


# ---------- mail sync ----------

def run_sync(session):
    if not IMAP_PASSWORD:
        return None, "IMAP_PASSWORD is not set, so the inbox cannot be read yet."
    try:
        n = sync(session, IMAP_HOST, IMAP_USER, IMAP_PASSWORD, DOMAIN, IMAP_FOLDERS)
        set_meta(session, "last_sync", str(time.time()))
        session.commit()
        return n, None
    except Exception as e:  # show the reason instead of crashing the page
        session.rollback()
        return None, f"Could not read the inbox: {e}"


def sync_and_report(session):
    n, err = run_sync(session)
    if err:
        st.session_state.sync_err = err
    else:
        st.session_state.pop("sync_err", None)
        if n:
            st.toast(f"📨 {n} new message(s)")
    return n


with st.sidebar:
    st.header("📬 Mail Manager")
    st.caption(DOMAIN)
    if st.button("🔄 Check for new mail", use_container_width=True, type="primary"):
        with st.spinner("Checking the inbox"):
            sync_and_report(S)
    auto = st.toggle("Check automatically every minute", value=st.session_state.get("auto", True), key="auto")

    @st.fragment(run_every="60s" if auto else None)
    def auto_check():
        s2 = factory()()
        try:
            last = float(get_meta(s2, "last_sync", "0") or 0)
            n = 0
            if auto and IMAP_PASSWORD and time.time() - last > 55:
                n = sync_and_report(s2)
                last = float(get_meta(s2, "last_sync", "0") or 0)
        finally:
            s2.close()
        if n:
            st.rerun(scope="app")
        st.caption("Last checked " + (local(datetime.fromtimestamp(last, timezone.utc), "%H:%M") if last else "never"))

    auto_check()
    if st.session_state.get("sync_err"):
        st.error(st.session_state.sync_err)
    st.divider()
    if st.button("Sign out", use_container_width=True):
        st.session_state.ok = False
        st.rerun()


# ---------- headline numbers ----------

summary = dict(S.query(Address.status, func.count()).group_by(Address.status).all())
today_start = datetime.combine(datetime.now(LAGOS).date(), dtime.min, LAGOS)
mails_today = S.query(func.count(Message.id)).filter(Message.received_at >= today_start).scalar()
due_soon_cut = utcnow() + timedelta(days=14)
due_soon = (S.query(func.count(Address.id))
            .filter(Address.status.in_(COOLING), Address.cool_until <= due_soon_cut).scalar())

m = st.columns(4)
m[0].metric("🟢 Available", summary.get("available", 0))
m[1].metric("🔵 Cooling down", summary.get("delivered", 0) + summary.get("cooling", 0),
            f"{due_soon} end within 14 days" if due_soon else None, delta_color="off")
m[2].metric("🟠 Deactivate now", summary.get("pending_deactivation", 0))
m[3].metric("📨 Mails today", mails_today)

tab_today, tab_mail, tab_addr, tab_gen, tab_store = st.tabs(
    ["🏠 Today", "📨 All mail", "📇 Addresses", "✨ Generate", "🗄️ Storage"])

# ---------- today ----------

with tab_today:
    left, right = st.columns([1, 1], gap="large")

    with left:
        st.subheader("Next address to use")
        labels = sorted(l for (l,) in S.query(Address.label).distinct().all() if l)
        pick_label = st.selectbox("Game or area", ["any"] + labels, key="next_label")
        nq = S.query(Address).filter(Address.status == "available")
        if pick_label != "any":
            nq = nq.filter(Address.label == pick_label)
        nxt = nq.order_by(Address.id).first()
        if nxt:
            st.code(nxt.email, language=None)
            st.caption(f"{nq.count()} available{' for ' + pick_label if pick_label != 'any' else ''}. Copy it, create the PSN account, then mark it.")
            if st.button("✅ Mark delivered and start the timer", type="primary", key="use_next"):
                set_status(nxt, "delivered", MONTHS)
                S.commit()
                st.toast(f"{nxt.email} delivered. Free again on {day(nxt.cool_until)} after deactivation.")
                st.rerun()
        else:
            st.info("No available addresses. Generate a batch in the ✨ Generate tab.")

        st.subheader("Latest codes")
        codes = (S.query(Message).filter(Message.code != "")
                 .order_by(Message.received_at.desc()).limit(5).all())
        if not codes:
            st.caption("Codes from Sony emails will show here.")
        for c in codes:
            st.markdown(f"**{c.to_addr}** · {local(c.received_at, '%d %b %H:%M')}")
            st.code(c.code, language=None)

    with right:
        st.subheader("🟠 Deactivate on PSN")
        pend = (S.query(Address).filter(Address.status == "pending_deactivation")
                .order_by(Address.cool_until).all())
        if not pend:
            st.success("Nothing to deactivate right now.")
        for a in pend:
            with st.container(border=True):
                c1, c2 = st.columns([3, 1.4])
                c1.markdown(f"**{a.email}**  \n{a.label or 'no label'} · used {day(a.delivered_at)}")
                if c2.button("Done ✓", key=f"deact_{a.id}", help="I deactivated it on PSN. Put it back in the pool."):
                    set_status(a, "available", MONTHS)
                    S.commit()
                    st.toast(f"{a.email} is available again.")
                    st.rerun()

        st.subheader("Coming up in the next 14 days")
        soon = (S.query(Address).filter(Address.status.in_(COOLING), Address.cool_until <= due_soon_cut)
                .order_by(Address.cool_until).all())
        if not soon:
            st.caption("Nothing ends in the next two weeks.")
        for a in soon:
            d = days_left(a)
            st.markdown(f"**{a.email}** · ends {day(a.cool_until)} ({'today' if d <= 0 else f'{d} days'})")
            st.progress(progress(a))

# ---------- all mail ----------

with tab_mail:
    c1, c2, c3 = st.columns([3, 1, 1])
    q = c1.text_input("Search address, sender or subject", key="q_inbox", placeholder="fc26 or PlayStation").strip().lower()
    only_codes = c2.toggle("Only with codes")
    folder = c3.selectbox("Folder", ["all"] + IMAP_FOLDERS)
    query = S.query(Message)
    if q:
        like = f"%{q}%"
        query = query.filter(Message.to_addr.like(like) | func.lower(Message.subject).like(like)
                             | func.lower(Message.from_addr).like(like))
    if only_codes:
        query = query.filter(Message.code != "")
    if folder != "all":
        query = query.filter(Message.folder == folder)
    total = query.count()
    rows = query.order_by(Message.received_at.desc()).limit(80).all()
    st.caption(f"{total} messages. Showing the newest {len(rows)}.")
    if not rows:
        st.info("No mail yet. Send a test email to any address on your domain, then press Check for new mail.")
    for msg in rows:
        head = f"{local(msg.received_at, '%d %b %H:%M')} · {msg.to_addr} · {msg.subject or '(no subject)'}"
        if msg.code:
            head = f"🔑 {msg.code} · " + head
        if msg.folder.lower() != "inbox":
            head += f"  ⚠️ {msg.folder}"
        with st.expander(head):
            st.caption(f"From {msg.from_addr}")
            if msg.code:
                st.code(msg.code, language=None)
            st.text(msg.text[:5000])

# ---------- addresses ----------

with tab_addr:
    c1, c2, c3 = st.columns(3)
    f_status = c1.selectbox("Status", ["any"] + STATUSES, format_func=lambda s: NICE.get(s, s))
    labels = sorted(l for (l,) in S.query(Address.label).distinct().all() if l)
    f_label = c2.selectbox("Label", ["any"] + labels)
    f_q = c3.text_input("Search address").strip().lower()

    aq = S.query(Address)
    if f_status != "any":
        aq = aq.filter(Address.status == f_status)
    if f_label != "any":
        aq = aq.filter(Address.label == f_label)
    if f_q:
        aq = aq.filter(Address.email.like(f"%{f_q}%"))
    atotal = aq.count()
    addrs = aq.order_by(Address.id.desc()).limit(500).all()
    counts = dict(S.query(Message.to_addr, func.count()).group_by(Message.to_addr).all())

    if addrs:
        df = pd.DataFrame([{
            "id": a.id, "Address": a.email, "Status": a.status, "Label": a.label,
            "Mails": counts.get(a.email, 0), "Used on": day(a.delivered_at),
            "Free after": day(a.cool_until), "Cooldown": progress(a) if a.status in COOLING else None,
            "Note": a.note,
        } for a in addrs])
        st.caption("Edit Status, Label or Note right in the table, then press Save changes. "
                   "Setting Status to delivered starts the timer today.")
        edited = st.data_editor(
            df, hide_index=True, use_container_width=True, key="addr_editor",
            disabled=["id", "Address", "Mails", "Used on", "Free after", "Cooldown"],
            column_config={
                "id": None,
                "Status": st.column_config.SelectboxColumn(options=STATUSES, required=True),
                "Cooldown": st.column_config.ProgressColumn(min_value=0, max_value=1, format="percent"),
                "Mails": st.column_config.NumberColumn(width="small"),
            })
        st.caption(f"{atotal} matching. Showing the newest {len(addrs)}.")
        if st.button("💾 Save changes", type="primary"):
            by_id = {a.id: a for a in addrs}
            changed = 0
            for (_, old), (_, new) in zip(df.iterrows(), edited.iterrows()):
                a = by_id[int(new["id"])]
                if new["Status"] != old["Status"]:
                    set_status(a, new["Status"], MONTHS)
                    changed += 1
                if (new["Label"] or "") != (old["Label"] or "") or (new["Note"] or "") != (old["Note"] or ""):
                    a.label, a.note = (new["Label"] or "").strip()[:80], new["Note"] or ""
                    changed += 1
            S.commit()
            st.toast(f"Saved {changed} change(s).")
            st.rerun()

        st.divider()
        pick = st.selectbox("Open one address", [""] + [a.email for a in addrs])
        if pick:
            a = S.query(Address).filter(Address.email == pick).one()
            st.markdown(f"### {a.email}")
            st.markdown(f"{NICE.get(a.status, a.status)} · {a.label or 'no label'} · created {day(a.created_at)}")
            if a.status in COOLING and a.cool_until:
                d = days_left(a)
                st.progress(progress(a), text=f"Used {day(a.delivered_at)} · free after {day(a.cool_until)} · {max(d, 0)} days left")
            elif a.status == "pending_deactivation":
                st.warning(f"Cooldown ended {day(a.cool_until)}. Deactivate it on PSN, then mark it available.")

            with st.expander("Change status or set the date it was used"):
                d1, d2 = st.columns(2)
                new_status = d1.selectbox("Status", STATUSES, index=STATUSES.index(a.status),
                                          format_func=lambda s: NICE.get(s, s), key="one_status")
                used_on = d2.date_input("Date it was used", value=(aware(a.delivered_at) or utcnow()).astimezone(LAGOS).date(),
                                        help="For accounts sold before you started using this app. The timer counts from this date.")
                if st.button("Apply"):
                    start = datetime.combine(used_on, dtime(12), LAGOS).astimezone(timezone.utc)
                    set_status(a, new_status, MONTHS, delivered_on=start if new_status in COOLING else None)
                    S.commit()
                    advance(S)
                    st.rerun()

            msgs = S.query(Message).filter(Message.to_addr == pick).order_by(Message.received_at.desc()).limit(50).all()
            if not msgs:
                st.caption("No mail for this address yet.")
            for msg in msgs:
                with st.expander(f"{'🔑 ' + msg.code + ' · ' if msg.code else ''}{local(msg.received_at, '%d %b %H:%M')} · {msg.subject or '(no subject)'}"):
                    st.caption(f"From {msg.from_addr}")
                    if msg.code:
                        st.code(msg.code, language=None)
                    st.text(msg.text[:5000])
    else:
        st.info("No addresses yet. Use the ✨ Generate tab.")

# ---------- generate ----------

with tab_gen:
    with st.form("gen"):
        g1, g2 = st.columns(2)
        count = g1.number_input("How many", min_value=1, max_value=2000, value=50)
        length = g2.selectbox("Random part length", [8, 6],
                              format_func=lambda n: f"{n} characters" + (" (safest)" if n == 8 else " (shorter)"))
        g3, g4 = st.columns(2)
        prefix = g3.text_input("Prefix (optional)", placeholder="fc26")
        label = g4.text_input("Game or area label", placeholder="EA FC 26")
        go = st.form_submit_button("✨ Generate addresses", type="primary")
    if go:
        made = generate(S, count, DOMAIN, prefix, label, length)
        st.session_state.last_batch = made
        st.session_state.last_label = label
        st.rerun()  # reload so the other tabs show the new batch
    batch = st.session_state.get("last_batch")
    if batch:
        st.success(f"{len(batch)} addresses created and saved.")
        st.code("\n".join(batch), language=None)
        csv = "email,label,status\n" + "\n".join(f"{e},{st.session_state.get('last_label', '')},available" for e in batch)
        st.download_button("⬇️ Download CSV", csv, file_name="addresses.csv", mime="text/csv")

# ---------- storage ----------

with tab_store:
    n_msgs = S.query(func.count(Message.id)).scalar()
    n_addr = S.query(func.count(Address.id)).scalar()
    size = storage_info(S)
    st.markdown("Each email's text and code are copied into your database. "
                "The original stays in your Private Email inbox (30 GB) whatever you do here.")
    s1, s2, s3 = st.columns(3)
    s1.metric("Saved emails", f"{n_msgs:,}")
    s2.metric("Addresses", f"{n_addr:,}")
    if size is not None:
        s3.metric("Database size", f"{size / 1024 ** 2:.1f} MB of 1,024 MB")
        st.progress(min(size / FREE_DB_BYTES, 1.0))
        if n_msgs:
            per = size / max(n_msgs, 1)
            room = max(FREE_DB_BYTES - size, 0) / per
            st.caption(f"At your current average, about {int(room):,} more emails fit before the free 1 GB is full. "
                       "If this database is shared with another app, that app uses the same 1 GB.")
    else:
        s3.metric("Database", "local file")

    st.subheader("Clean up old emails")
    keep_days = st.number_input("Delete saved emails older than this many days", min_value=7, value=60, step=1)
    keep_codes = st.checkbox("Keep emails that contain a code", value=True)
    old_q = S.query(Message).filter(Message.received_at < utcnow() - timedelta(days=int(keep_days)))
    if keep_codes:
        old_q = old_q.filter(Message.code == "")
    n_old = old_q.count()
    st.caption(f"{n_old:,} saved emails match. This only removes the app's copy, not the email in your inbox.")
    if st.button(f"🧹 Delete {n_old:,} old emails", disabled=n_old == 0):
        old_q.delete(synchronize_session=False)
        S.commit()
        st.toast(f"Deleted {n_old:,} old emails.")
        st.rerun()
