import os
import secrets
import time
from datetime import datetime, time as dtime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st
from sqlalchemy import false, func

from core import ui
from core import guard
from core.accounts import Vault, clean_totp, live_code, new_key, new_password
from core.backup import BackupError, make_backup, read_backup, restore
from sqlalchemy import select

from core import games as G
from core import sales as SL
from core.db import (STATUSES, Address, Message, Sale, encrypt_old_messages, get_meta, key_check, make_session_factory,
                     other_tables, purge_old_messages,
                     migrate, set_meta, storage_info, utcnow)
from core.gen import generate
from core import importer as IM
from core import codes as BC
from core import ocr as OCR
from core import shorthand as SH
from core import whatsapp as WA
from core import gauth as GA
from core.imap_sync import sync
from core.lifecycle import COOLING, advance, aware, backfill, days_left, progress, set_status
from core.ui import e, html, pill

ASSETS = Path(__file__).parent / "assets"
st.set_page_config(page_title="Moski Mail", page_icon=str(ASSETS / "icon.png"),
                   layout="wide", initial_sidebar_state="auto")
ui.apply()
LAGOS = ZoneInfo("Africa/Lagos")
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
DATABASE_URL = cfg("DATABASE_URL") or ("sqlite:///mails.db" if cfg("ALLOW_LOCAL_DB") == "1" else "")
RETENTION_DAYS = int(cfg("EMAIL_RETENTION_DAYS", "30") or 0)
IDLE_MINUTES = int(cfg("IDLE_MINUTES", "30") or 30)
MONTHS = int(cfg("COOLDOWN_MONTHS", "6") or 6)
SCHEMA_VERSION = 6  # bump whenever columns are added, so a cached connection is rebuilt

try:
    VAULT = Vault(cfg("SECRET_KEY"))
    VAULT_ERR = ""
except Exception:
    VAULT, VAULT_ERR = Vault(""), "SECRET_KEY is not a valid key. Replace it with a freshly generated one."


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


def local(dt, fmt="%d %b %Y, %H:%M"):
    if dt is None:
        return ""
    return aware(dt).astimezone(LAGOS).strftime(fmt)


def day(dt):
    return local(dt, "%d %b %Y")


def short(dt):
    """Gmail style: time for today, date otherwise."""
    if dt is None:
        return ""
    d = aware(dt).astimezone(LAGOS)
    return d.strftime("%H:%M") if d.date() == datetime.now(LAGOS).date() else d.strftime("%d %b")


# ---------- sign in ----------

if not DATABASE_URL:
    st.error("DATABASE_URL is not set, so the app has nowhere safe to keep your data. "
             "Add your Neon connection string to the app secrets, then reboot.")
    st.stop()

if not APP_PASSWORD:
    st.error("APP_PASSWORD is not set. Add it to the app secrets before using this app.")
    st.stop()

_migrated(SCHEMA_VERSION)
S = factory()()


def client_id():
    """Where the visitor connects from. Anything unexpected counts as one shared 'unknown'."""
    try:
        fwd = (st.context.headers or {}).get("X-Forwarded-For", "")
    except Exception:
        fwd = ""
    ip = fwd.split(",")[0].strip() if isinstance(fwd, str) else ""
    if not ip:
        raw = getattr(st.context, "ip_address", None)
        ip = raw if isinstance(raw, str) else ""
    return ip[:64] or "unknown"


now_ts = time.time()
if st.session_state.get("ok") and now_ts - st.session_state.get("last_active", now_ts) > IDLE_MINUTES * 60:
    st.session_state.ok = False
    st.session_state.idle_out = True
if st.session_state.get("ok"):
    st.session_state.last_active = now_ts

if not st.session_state.get("ok"):
    html('<div style="height:7vh"></div>')
    _, pic, _, mid, _ = st.columns([0.15, 1.05, 0.2, 0.9, 0.3], vertical_alignment="center")
    with pic:
        st.image(str(ASSETS / "signin.jpg"), width="stretch")
    with mid:
        st.image(str(ASSETS / "logo.png"), width=92)
        html('<div class="brand" style="font-size:20px;margin-top:6px">Moski Mail</div>')
        html(f'<div class="meta">Sign in to manage {e(DOMAIN)}</div>')
        if st.session_state.get("idle_out"):
            st.info(f"Signed out after {IDLE_MINUTES} minutes without activity.")
        who = client_id()
        wait = guard.locked_for(S, who)
        with st.form("login", border=False):
            pw = st.text_input("Password", type="password", label_visibility="collapsed", placeholder="Password")
            submitted = st.form_submit_button("Sign in", type="primary", width="stretch")
        if wait:
            st.error(f"Too many wrong passwords. Try again in {wait // 60 + 1} minute(s).")
        elif submitted:
            if secrets.compare_digest(pw.encode(), APP_PASSWORD.encode()):
                guard.clear(S, who)
                st.session_state.ok = True
                st.session_state.last_active = time.time()
                st.session_state.pop("idle_out", None)
                st.rerun()
            else:
                time.sleep(1)  # slows down guessing
                left = guard.record_failure(S, who)
                if left:
                    st.error(f"Wrong password. {left} {'try' if left == 1 else 'tries'} left.")
                else:
                    st.error("Too many wrong passwords. Sign in is locked for 15 minutes.")
    st.stop()

# The catch-all mailbox is where mail lands, not an address to give out.
if not st.session_state.get("mailbox_cleaned"):
    S.query(Address).filter(Address.email == IMAP_USER.lower()).delete()
    S.commit()  # always end the transaction so no lock is left open
    st.session_state.mailbox_cleaned = True

if not st.session_state.get("mail_tidy"):
    for _ in range(20):  # up to 6,000 old copies per visit
        if not encrypt_old_messages(S, VAULT):
            break
    purge_old_messages(S, RETENTION_DAYS)
    st.session_state.mail_tidy = True

# Timer housekeeping on every load: give old delivered rows a timer, then
# move anything whose time is up to pending deactivation.
if not st.session_state.get("backfilled"):
    backfill(S, MONTHS)
    st.session_state.backfilled = True
moved = advance(S)
if moved:
    st.toast(f"{moved} account(s) finished their {MONTHS} month cooldown and need deactivating.")

if not st.session_state.get("games_backfilled"):
    G.backfill_from_labels(S)
    st.session_state.games_backfilled = True

if "key_check" not in st.session_state:
    st.session_state.key_check = key_check(S, VAULT)
_checked, _unreadable = st.session_state.key_check
if _unreadable and not VAULT.ready:
    st.error("SECRET_KEY is missing, so the saved passwords and 2 step keys cannot be opened. "
             "Add the same key you used before to the app secrets and reboot. "
             "If it is lost, restore your latest backup instead.")
elif _unreadable:
    st.error(f"{_unreadable} of the last {_checked} saved passwords cannot be opened with the current SECRET_KEY. "
             "The key was probably changed. Put the original key back in the app secrets and reboot, "
             "or restore your latest backup. Do not save new accounts until this is fixed.")

IS_SET_UP = Address.account_created_at.isnot(None)
NOT_SET_UP = Address.account_created_at.is_(None)


# ---------- mail sync ----------

def run_sync(session):
    if not IMAP_PASSWORD:
        return None, "IMAP_PASSWORD is not set, so the inbox cannot be read yet."
    try:
        n = sync(session, IMAP_HOST, IMAP_USER, IMAP_PASSWORD, DOMAIN, IMAP_FOLDERS,
                 lock=VAULT.lock_text if VAULT.ready else None)
        set_meta(session, "last_sync", str(time.time()))
        session.commit()
        return n, None
    except Exception as ex:  # show the reason instead of crashing the page
        session.rollback()
        return None, f"Could not read the inbox: {ex}"


def sync_and_report(session):
    n, err = run_sync(session)
    if err:
        st.session_state.sync_err = err
    else:
        st.session_state.pop("sync_err", None)
        if n:
            st.toast(f"{n} new message(s)")
    return n


st.logo(str(ASSETS / "logo.png"), size="large")

def detect_phone():
    pref = st.session_state.get("layout_pref") or "Auto"
    if pref != "Auto":
        return pref == "Phone"
    try:
        ua = (st.context.headers or {}).get("User-Agent", "")
    except Exception:
        ua = ""
    return isinstance(ua, str) and any(k in ua for k in ("iPhone", "Android", "Mobile", "iPad"))


PHONE = detect_phone()

with st.sidebar:
    html(f'<div class="brand">Moski Mail <span>/ {e(DOMAIN)}</span></div>')
    st.write("")
    if st.button("Check for new mail", width="stretch", type="primary"):
        with st.spinner("Checking"):
            sync_and_report(S)
    auto = st.toggle("Check every minute", value=st.session_state.get("auto", True), key="auto")

    @st.fragment(run_every="60s" if auto else None)
    def auto_check():
        if time.time() - st.session_state.get("last_active", time.time()) > IDLE_MINUTES * 60:
            st.rerun(scope="app")  # the main page signs out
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
        when = local(datetime.fromtimestamp(last, timezone.utc), "%H:%M") if last else "never"
        html(f'<div class="meta">Last checked {e(when)}</div>')

    auto_check()
    if st.session_state.get("sync_err"):
        st.error(st.session_state.sync_err)
    st.write("")
    st.segmented_control("Layout", ["Auto", "Phone", "Desktop"], default="Auto", key="layout_pref",
                         help="Auto picks the phone layout on phones.")
    if st.button("Sign out", width="stretch"):
        st.session_state.ok = False
        st.rerun()


# ---------- shared pieces ----------

@st.fragment(run_every=2)
def live_totp(key: str, caption: str):
    """A 2FA code that updates by itself, like the Authenticator app."""
    code, left = live_code(key)
    html(f'<div class="eyebrow" style="margin-top:10px">{e(caption)}</div>')
    st.code(code, language=None)
    html(f'<div class="meta">Changes in {left}s</div>{ui.bar(left / 30)}')


def vault_setup_notice():
    st.warning(VAULT_ERR or "Add a SECRET_KEY to the app secrets before saving passwords. "
               "It encrypts every password and 2FA key in the database.")
    html('<div class="meta">Here is a fresh key. In Streamlit, open Manage app, Settings, Secrets, add the line '
         'below, save, and reboot. Keep a copy somewhere safe: without it the saved passwords cannot be read.</div>')
    st.code(f'SECRET_KEY = "{new_key()}"', language=None)


def message_view(msg):
    """Right hand reading pane."""
    with st.container(border=True):
        html(f'<h3 style="margin:0 0 6px">{e(msg.subject or "(no subject)")}</h3>')
        folder = "" if msg.folder.lower() == "inbox" else f' &nbsp;<span class="pill folder">{e(msg.folder)}</span>'
        html(f'<div class="meta"><b>From</b> {e(msg.from_addr)}<br><b>To</b> {e(msg.to_addr)}'
             f'<br>{e(local(msg.received_at))}{folder}</div>')
        if msg.code:
            html('<div class="eyebrow" style="margin-top:14px">Verification code</div>')
            st.code(msg.code, language=None)
        st.divider()
        st.text(VAULT.unlock_text(msg.text)[:8000] or "(empty message)")


def message_list(rows, key):
    """Phone version of the mail list: tap a message to open it in place."""
    for m in rows:
        label = (f"{m.code} · " if m.code else "") + f"{m.to_addr.removesuffix('@' + DOMAIN)} · " \
                f"{m.subject or '(no subject)'} · {short(m.received_at)}"
        if m.folder.lower() != "inbox":
            label += f" [{m.folder}]"
        with st.expander(label):
            html(f'<div class="meta"><b>From</b> {e(m.from_addr)}<br>{e(local(m.received_at))}</div>')
            if m.code:
                st.code(m.code, language=None)
            st.text(VAULT.unlock_text(m.text)[:4000] or "(empty message)")


def message_table(rows, key):
    """Left hand list. Returns the selected message or None."""
    df = pd.DataFrame([{
        "When": short(m.received_at), "Code": m.code or "",
        "To": m.to_addr.removesuffix("@" + DOMAIN),
        "Subject": (m.subject or "(no subject)") + ("" if m.folder.lower() == "inbox" else f"  [{m.folder}]"),
    } for m in rows])
    ev = st.dataframe(df, hide_index=True, width="stretch", on_select="rerun",
                      selection_mode="single-row", key=key, height=min(38 + 35 * len(rows), 560),
                      column_config={"When": st.column_config.TextColumn(width=62),
                                     "Code": st.column_config.TextColumn(width=72),
                                     "To": st.column_config.TextColumn(width="medium")})
    picked = getattr(getattr(ev, "selection", None), "rows", None) or []
    return rows[picked[0]] if picked else None


def mail_for(address, limit=5):
    return (S.query(Message).filter(Message.to_addr == address)
            .order_by(Message.received_at.desc()).limit(limit).all())


# ---------- headline numbers ----------

summary = dict(S.query(Address.status, func.count()).filter(IS_SET_UP).group_by(Address.status).all())
n_unset = S.query(func.count(Address.id)).filter(NOT_SET_UP, Address.status == "available").scalar()
today_start = datetime.combine(datetime.now(LAGOS).date(), dtime.min, LAGOS)
mails_today = S.query(func.count(Message.id)).filter(Message.received_at >= today_start).scalar()
soon_cut = utcnow() + timedelta(days=14)
n_ready = summary.get("available", 0)
n_cool = (S.query(func.count(Address.id)).filter(Address.status.in_(COOLING)).scalar())
n_pend = S.query(func.count(Address.id)).filter(Address.status == "pending_deactivation").scalar()

if PHONE:
    p1, p2 = st.columns([1, 1], vertical_alignment="center")
    p1.image(str(ASSETS / "logo.png"), width=44)
    if p2.button("Check mail", type="primary", width="stretch", key="phone_check"):
        with st.spinner("Checking"):
            sync_and_report(S)
    if st.session_state.get("sync_err"):
        st.error(st.session_state.sync_err)

html(f'''<div class="stats">
  <span><b>{n_ready:,}</b>ready to sell</span>
  <span><b>{n_unset:,}</b>emails to set up</span>
  <span><b>{n_cool:,}</b>cooling down</span>
  <span class="{'warn' if n_pend else ''}"><b>{n_pend:,}</b>to deactivate</span>
  <span><b>{mails_today:,}</b>{"email" if mails_today == 1 else "emails"} today</span>
</div>''')

GAMES = G.all_games(S)
GAME_NAMES = [g.name for g in GAMES]
GAME_BY_NAME = {g.name: g for g in GAMES}


def ids_with_games(names):
    """Select of account ids that hold every one of these games."""
    if any(n not in GAME_BY_NAME for n in names):  # a game no account has yet: nothing can match
        return select(Address.id).where(false())
    sub = G.having_all(S, [GAME_BY_NAME[n].id for n in names])
    return select(sub.c.address_id)


def games_text(names):
    return ", ".join(names) if names else "No games yet"


def pick_ready(query, wanted, exact):
    """Best ready account for the wanted games, plus how many match.

    The one with the fewest extra games comes first, so an account loaded with games is not given away when a
    smaller one does the job. Among equals, the one set up longest ago goes first."""
    rows = query.order_by(Address.account_created_at).limit(3000).all()
    if wanted:
        gba = G.games_by_account(S, [a.id for a in rows])
        want = {w.lower() for w in wanted}
        if exact:
            rows = [a for a in rows if {n.lower() for n in gba.get(a.id, [])} == want]
        rows.sort(key=lambda a: len(gba.get(a.id, [])))  # stable, so the older one wins a tie
    return (rows[0] if rows else None), len(rows)


def next_free(wanted):
    """When no account with these games is ready: the soonest one to come back, and how many are on the way."""
    q = S.query(Address).filter(Address.status.in_(["delivered", "cooling", "pending_deactivation"]),
                                Address.id.in_(ids_with_games(wanted)))
    rows = q.all()
    due = [a for a in rows if a.status == "pending_deactivation"]
    cooling = sorted((a for a in rows if a.status != "pending_deactivation"),
                     key=lambda a: aware(a.cool_until) or utcnow())
    return due, cooling


def switch_to_authenticator(acc, key):
    """Save a 2 step key when an account moves from backup codes to Google Authenticator."""
    with st.expander("Switch to Authenticator", expanded=False):
        html('<div class="meta">On PSN, turn on 2 step verification with an authenticator app. When it shows the QR code, '
             'take a screenshot and upload it here (or copy the key under it). Add it to Google Authenticator too, '
             'then type the code this app shows to finish on PSN.</div>')
        shot = st.file_uploader("QR screenshot", type=["png", "jpg", "jpeg", "webp"], key=f"sw_shot_{key}_{acc.id}",
                                label_visibility="collapsed")
        typed = st.text_input("Or the key", key=f"sw_key_{key}_{acc.id}", type="password",
                              placeholder="Or paste the key under the QR code")
        found = clean_totp(typed)
        if shot and not found:
            try:
                usable = [x for x in GA.read_image(shot.getvalue())["entries"] if x["usable"]]
                found = usable[0]["secret"] if usable else ""
            except Exception:
                found = ""
            if not found:
                st.warning("No 2 step QR code found in that picture. Paste the key instead.")
        if (typed or shot) and found:
            live_totp(found, "Type this on PSN to finish")
            if st.button("Save key", type="primary", key=f"sw_save_{key}_{acc.id}"):
                acc.totp_enc = VAULT.lock(found)
                S.commit()
                st.toast(f"{acc.email} now has live 2 step codes.")
                st.rerun()
        elif typed and not found:
            st.warning("That does not look like a 2 step key.")


def backup_code_box(acc, key):
    """Next unused backup code for an account, with a button to mark it given."""
    left, total = BC.counts(S, [acc.id]).get(acc.id, (0, 0))
    if not total:
        return False
    bc, code = BC.next_code(S, VAULT, acc.id)
    html(f'<div class="eyebrow" style="margin-top:10px">Next backup code · {left} of {total} left</div>')
    if not bc:
        st.warning("All backup codes are used.")
        if not acc.totp_enc:
            switch_to_authenticator(acc, key)
        return True
    st.code(code, language=None)
    if left <= BC.LOW:
        html(f'<div class="meta" style="color:#b45309">Only {left} left.'
             f'{" Switch this account to Authenticator soon." if not acc.totp_enc else ""}</div>')
        if not acc.totp_enc:
            switch_to_authenticator(acc, key)
    if st.button("Mark this code as given", key=f"bc_used_{key}_{acc.id}"):
        BC.mark_used(S, bc)
        S.commit()
        st.toast(f"Marked {code} as used. {left - 1} left.")
        st.rerun()
    return True


def deliver_form(acc, key, gnames):
    """Customer details (all optional) and the Mark delivered button."""
    with st.expander("Customer details (optional)", expanded=False):
        c1, c2 = st.columns(2)
        cust = c1.text_input("Customer", key=f"cust_{key}_{acc.id}", placeholder="Name")
        phone = c2.text_input("WhatsApp", key=f"phone_{key}_{acc.id}", placeholder="0803...")
        c3, c4 = st.columns(2)
        price = c3.text_input("Price (₦)", key=f"price_{key}_{acc.id}", placeholder="15000")
        note = c4.text_input("Note", key=f"note_{key}_{acc.id}", placeholder="Optional")
    if st.button("Mark delivered", type="primary", key=f"deliver_{key}_{acc.id}"):
        SL.record_sale(S, acc, gnames, cust, phone, SL.parse_price(price), note)
        set_status(acc, "delivered", MONTHS)
        S.commit()
        st.toast(f"{acc.email} delivered{' to ' + cust if cust else ''}. Cooldown ends {day(acc.cool_until)}.")
        st.rerun()


def sell_card(base_query, key, wanted=(), exact=False, empty_text="No accounts ready."):
    nxt, n = pick_ready(base_query, wanted, exact)
    if not nxt:
        html(f'<div class="empty">{e(empty_text)}</div>')
        return
    html('<div class="meta"><b>Email</b></div>')
    st.code(nxt.email, language=None)
    pw = VAULT.unlock(nxt.password_enc)
    if pw:
        html('<div class="meta"><b>Password</b></div>')
        if st.toggle("Show password", key=f"show_{key}_{nxt.id}"):
            st.code(pw, language=None)
    gnames = G.games_by_account(S, [nxt.id]).get(nxt.id, [])
    left, total = BC.counts(S, [nxt.id]).get(nxt.id, (0, 0))
    html(f'<div class="meta"><b>Games</b> {e(games_text(gnames))}'
         f'{"<br><b>Backup codes</b> " + str(left) + " of " + str(total) + " left" if total else ""}'
         f'{"<br><b>Online ID</b> " + e(nxt.psn_id) if nxt.psn_id else ""}'
         f'<br>{n:,} matching account{"" if n == 1 else "s"} ready. Send the details, then mark it.</div>')
    st.write("")
    deliver_form(nxt, key, gnames)

def account_state(a):
    if a.status == "available":
        return "Ready" if a.account_created_at else "To set up"
    return ui.LABELS.get(a.status, a.status)


# ---------- quick find ----------

qf = st.text_input("Find", key="quick_find", label_visibility="collapsed",
                   placeholder="Find: email, Online ID, name or number")
if qf.strip():
    hits = SL.find_accounts(S, qf)
    if not hits:
        html('<div class="empty" style="padding:6px 0 14px">No account matches that.</div>')
    else:
        ids = [a.id for a in hits]
        hit_games = G.games_by_account(S, ids)
        hit_sales = SL.last_sale_for(S, ids)
        for i, a in enumerate(hits):
            gn = hit_games.get(a.id, [])
            with st.expander(f"`{a.email}`   ·   {account_state(a)}   ·   {games_text(gn)}", expanded=(i == 0)):
                q1, q2 = st.columns([1, 1], gap="large")
                with q1:
                    pw = VAULT.unlock(a.password_enc)
                    if pw:
                        if st.toggle("Show password", key=f"qf_pw_{a.id}"):
                            st.code(pw, language=None)
                    k = VAULT.unlock(a.totp_enc)
                    if k and (i == 0 or st.toggle("Show 2 step code", key=f"qf_2fa_{a.id}")):
                        live_totp(k, "2 step code")
                    backup_code_box(a, "qf")
                    latest = (S.query(Message).filter(Message.to_addr == a.email, Message.code != "")
                              .order_by(Message.received_at.desc()).first())
                    if latest:
                        html(f'<div class="eyebrow" style="margin-top:10px">Latest code from Sony · '
                             f'{e(short(latest.received_at))}</div>')
                        st.code(latest.code, language=None)
                with q2:
                    sale = hit_sales.get(a.id)
                    html(f'<div style="margin-bottom:6px">{pill(a.status)}</div>'
                         f'<div class="meta"><b>Games</b> {e(games_text(gn))}'
                         + (f'<br><b>Online ID</b> {e(a.psn_id)}' if a.psn_id else "")
                         + (f'<br><b>Free after</b> {e(day(a.cool_until))}' if a.cool_until else "")
                         + (f'<br><b>Sold to</b> {e(sale.customer or "unnamed")}'
                            f'{" · " + e(sale.phone) if sale.phone else ""} on {e(day(sale.sold_at))}'
                            f'{" for ₦" + format(sale.price, ",") if sale.price else ""}' if sale else "")
                         + '</div>')
                    st.write("")
                    if a.status == "available" and a.account_created_at:
                        deliver_form(a, "qf", gn)
                    elif a.status == "pending_deactivation":
                        if st.button("Deactivated on PSN, make it ready", key=f"qf_done_{a.id}"):
                            set_status(a, "available", MONTHS)
                            S.commit()
                            st.rerun()
    st.write("")

tab_today, tab_games, tab_setup, tab_mail, tab_acc, tab_sales, tab_gen, tab_store = st.tabs(
    ["Today", "Games", "Set up", "Inbox", "Accounts", "Sales", "Add", "Backup"],
    key="main_tab", on_change="rerun")
ALL_TABS = cfg("EAGER_TABS") == "1"  # tests render every tab; the live app only builds the one you see


def showing(tab):
    return ALL_TABS or getattr(tab, "open", True)

# ---------- today ----------

last_backup = float(get_meta(S, "last_backup", "0") or 0)
backup_due = (n_ready + n_cool + n_pend) > 0 and time.time() - last_backup > 7 * 86400

with tab_today:
    if showing(tab_today):
        if backup_due:
            st.warning("No backup in the last 7 days. Open the Backup tab and download one." if last_backup
                       else "You have no backup yet. Open the Backup tab and download one.")
        left, right = st.columns([1, 1], gap="large")

        with left:
            html('<div class="eyebrow">Next account to sell</div>')
            with st.container(border=True):
                from core.known_games import all_names
                have = {SH.norm(g) for g in GAME_NAMES}
                pick_from = GAME_NAMES + [g for g in all_names() if SH.norm(g) not in have]
                wanted = st.multiselect("Customer wants", pick_from, key="sell_games", accept_new_options=True,
                                        placeholder="Customer wants... type a game, e.g. GTA V")
                exact = st.toggle("Exactly these games, nothing extra", key="sell_exact") if wanted else False
                nq = S.query(Address).filter(Address.status == "available", IS_SET_UP)
                if wanted:
                    nq = nq.filter(Address.id.in_(ids_with_games(wanted)))
                sell_card(nq, "today", wanted, exact,
                          "No ready account has these games." if wanted else "No accounts ready. Set some up in the Set up tab.")
                if wanted and not pick_ready(nq, wanted, exact)[0]:
                    due, cooling = next_free(wanted)
                    if due:
                        html(f'<div class="meta" style="margin-top:6px"><b>{len(due)}</b> with these games '
                             f'{"is" if len(due) == 1 else "are"} waiting to be deactivated: '
                             + ", ".join(f"<code>{e(a.email)}</code>" for a in due[:3])
                             + '. Deactivate one and it is ready to sell.</div>')
                    if cooling:
                        html(f'<div class="meta" style="margin-top:6px">Next one back: <code>{e(cooling[0].email)}</code> '
                             f'on {e(day(cooling[0].cool_until))}'
                             + (f', and {len(cooling) - 1} more after it' if len(cooling) > 1 else '') + '.</div>')
                    if not due and not cooling:
                        html('<div class="meta" style="margin-top:6px">No account has these games at all yet.</div>')

            html('<div class="eyebrow" style="margin-top:22px">Recent codes from Sony</div>')
            codes = (S.query(Message).filter(Message.code != "")
                     .order_by(Message.received_at.desc()).limit(6).all())
            if not codes:
                html('<div class="empty">Codes from Sony emails will appear here.</div>')
            else:
                html("".join(
                    f'<div class="row"><span><span class="addr" style="font-size:13.5px">{e(c.to_addr)}</span></span>'
                    f'<span><code style="font-size:15px;letter-spacing:2px">{e(c.code)}</code>'
                    f'&nbsp;&nbsp;<span class="r">{e(short(c.received_at))}</span></span></div>' for c in codes))

        with right:
            html('<div class="eyebrow">Deactivate on PSN</div>')
            pend = (S.query(Address).filter(Address.status == "pending_deactivation")
                    .order_by(Address.cool_until).all())
            pend_games = G.games_by_account(S, [a.id for a in pend])
            with st.container(border=True):
                if not pend:
                    html('<div class="empty">Nothing to deactivate.</div>')
                else:
                    html(f'<div class="meta" style="margin-bottom:4px">{len(pend)} waiting. Sign in to each on PSN, '
                         'deactivate it, then press Done.</div>')
                for a in pend[:30]:
                    c1, c2 = st.columns([4, 1], vertical_alignment="center")
                    html(f'<div class="addr" style="font-size:13.5px">{e(a.email)}</div>'
                         f'<div class="meta">{e(games_text(pend_games.get(a.id)))} · due {e(day(a.cool_until))}</div>', c1)
                    if c2.button("Done", key=f"deact_{a.id}", help="Deactivated on PSN. Return it to the pool.",
                                 width="stretch"):
                        set_status(a, "available", MONTHS)
                        S.commit()
                        st.toast(f"{a.email} is ready to sell again.")
                        st.rerun()
                if len(pend) > 30:
                    html(f'<div class="meta">and {len(pend) - 30} more. Use quick find for a specific one.</div>')
                if len(pend) > 1:
                    with st.expander(f"Mark all {len(pend)} as done"):
                        html('<div class="meta">Only after you have deactivated every one of them on PSN.</div>')
                        sure_all = st.checkbox(f"Yes, all {len(pend)} are deactivated", key="deact_all_ok")
                        if st.button("Mark all done", disabled=not sure_all, key="deact_all"):
                            for a in pend:
                                set_status(a, "available", MONTHS)
                            S.commit()
                            st.toast(f"{len(pend)} accounts are ready to sell again.")
                            st.rerun()

            low_rows = [(a, BC.counts(S, [a.id]).get(a.id, (0, 0))) for a in
                        S.query(Address).filter(Address.status != "pending_deactivation", ((Address.totp_enc == "") | Address.totp_enc.is_(None)),
                                                Address.id.in_(select(BC.BackupCode.address_id).where(
                                                    BC.BackupCode.used_at.is_(None)).group_by(BC.BackupCode.address_id)
                                                    .having(func.count() <= BC.LOW))).all()]
            out_rows = (S.query(Address).filter(Address.status != "pending_deactivation", ((Address.totp_enc == "") | Address.totp_enc.is_(None)),
                                                Address.id.in_(select(BC.BackupCode.address_id)),
                                                ~Address.id.in_(select(BC.BackupCode.address_id).where(
                                                    BC.BackupCode.used_at.is_(None)))).all())
            if low_rows or out_rows:
                html('<div class="eyebrow" style="margin-top:22px">Backup codes running out</div>')
                html("".join(
                    f'<div class="row"><span class="addr" style="font-size:13.5px">{e(a.email)}</span>'
                    f'<span class="r" style="color:#b45309">{"none left" if a in out_rows else f"{c[0]} left"}</span></div>'
                    for a, c in [(x, (0, 0)) for x in out_rows] + low_rows))
                html('<div class="meta">Set up Google Authenticator on these before customers run out. '
                     'Find one with quick find and use "Switch to Authenticator".</div>')

            html('<div class="eyebrow" style="margin-top:22px">Cooldown ending in 14 days</div>')
            soon = (S.query(Address).filter(Address.status.in_(COOLING), Address.cool_until <= soon_cut)
                    .order_by(Address.cool_until).all())
            if not soon:
                html('<div class="empty">Nothing ends in the next two weeks.</div>')
            else:
                html("".join(
                    f'<div class="row" style="display:block"><div style="display:flex;justify-content:space-between">'
                    f'<span class="addr" style="font-size:13.5px">{e(a.email)}</span>'
                    f'<span class="r">{"today" if days_left(a) <= 0 else f"{days_left(a)} days"}</span></div>'
                    f'{ui.bar(progress(a))}</div>' for a in soon))

# ---------- games (folders) ----------

def folder_counts(d):
    parts = [f"<b>{d['ready']}</b> ready"]
    if d.get("setup"):
        parts.append(f"{d['setup']} to set up")
    if d.get("cooling"):
        parts.append(f"{d['cooling']} cooling")
    if d.get("pending"):
        parts.append(f'<span style="color:#b45309">{d["pending"]} to deactivate</span>')
    return " · ".join(parts)


def open_folder(kind, ref, title):
    st.session_state.folder = {"kind": kind, "ref": ref, "title": title}


def folder_grid(items, kind):
    if not items:
        html('<div class="empty">Nothing here yet. Tag accounts with games in Set up, Add or Accounts.</div>')
        return
    cols = st.columns(3, gap="small")
    for i, it in enumerate(items):
        with cols[i % 3]:
            with st.container(border=True):
                html(f'<div style="font-weight:600;font-size:14.5px;min-height:22px">{e(it["title"])}</div>'
                     f'<div class="meta" style="margin:2px 0 8px">{folder_counts(it)}</div>')
                st.button("Open", key=f"open_{kind}_{i}", on_click=open_folder,
                          args=(kind, it["ref"], it["title"]), width="stretch")


with tab_games:
    if showing(tab_games):
        folder = st.session_state.get("folder")
        if not folder:
            view = st.segmented_control("View", ["Bundles", "Single games"], default="Bundles", key="games_view",
                                        label_visibility="collapsed") or "Bundles"
            if view == "Bundles":
                html('<div class="meta" style="margin:4px 0 12px">Accounts grouped by their exact games. '
                     'These folders appear and disappear on their own as you tag accounts.</div>')
                items = [dict(b, ref=list(b["key"])) for b in G.bundles(S)]
                folder_grid(items, "bundle")
            else:
                with st.form("new_game", border=False):
                    n1, n2 = st.columns([3, 1], vertical_alignment="bottom")
                    new_name = n1.text_input("New game", placeholder="Add a game, e.g. Spider-Man 2",
                                             label_visibility="collapsed")
                    if n2.form_submit_button("Add game", width="stretch") and G.clean_name(new_name):
                        G.get_or_create(S, new_name)
                        S.commit()
                        st.rerun()
                stats = G.folder_stats(S)
                empty = {"ready": 0, "setup": 0, "cooling": 0, "pending": 0, "total": 0}
                items = [dict(stats.get(g.id, empty), title=g.name, ref=g.id) for g in GAMES]
                folder_grid(items, "game")
        else:
            kind, ref, title = folder["kind"], folder["ref"], folder["title"]
            top1, top2 = st.columns([1, 5], vertical_alignment="center")
            if top1.button("All folders"):
                st.session_state.pop("folder")
                st.rerun()

            if kind == "game":
                game = S.get(G.Game, ref)
                if not game:
                    st.session_state.pop("folder")
                    st.rerun()
                title = game.name
                members = S.query(Address).filter(Address.id.in_(ids_with_games([game.name])))
            else:
                match = next((b for b in G.bundles(S) if list(b["key"]) == list(ref)), None)
                ids = match["ids"] if match else []
                members = S.query(Address).filter(Address.id.in_(ids)) if ids else None
            html(f'<div style="font-weight:600;font-size:18px">{e(title)}</div>'
                 f'<div class="meta">{"Game folder: every account that includes this game" if kind == "game" else "Bundle: accounts with exactly these games"}</div>',
                 top2)

            rows = members.order_by(Address.id.desc()).all() if members is not None else []
            if not rows:
                html('<div class="empty">No accounts in this folder now.</div>')
            else:
                left, right = st.columns([1, 1.7], gap="large")
                with left:
                    html('<div class="eyebrow">Next account to sell from here</div>')
                    with st.container(border=True):
                        ready_q = members.filter(Address.status == "available", IS_SET_UP)
                        sell_card(ready_q, f"folder_{kind}", empty_text="Nothing ready in this folder.")
                    if kind == "game":
                        with st.expander("Rename or remove this folder"):
                            rn = st.text_input("New name", value=game.name, key=f"rn_{game.id}")
                            html('<div class="meta">Renaming to a name that already exists merges the two folders.</div>')
                            if st.button("Rename", key=f"rn_btn_{game.id}"):
                                kept = G.rename(S, game, rn)
                                S.commit()
                                open_folder("game", kept.id, kept.name)
                                st.rerun()
                            st.divider()
                            sure = st.checkbox("Remove the folder. The accounts stay.", key=f"rmg_ok_{game.id}")
                            if st.button("Remove folder", disabled=not sure, key=f"rmg_{game.id}"):
                                G.delete_game(S, game)
                                S.commit()
                                st.session_state.pop("folder")
                                st.rerun()
                with right:
                    gba = G.games_by_account(S, [a.id for a in rows])
                    def state(a):
                        if a.status == "available":
                            return "Ready" if a.account_created_at else "To set up"
                        return ui.LABELS.get(a.status, a.status)

                    fdf = pd.DataFrame([{
                        "Pick": False, "id": a.id,
                        "Email": a.email.removesuffix("@" + DOMAIN) if PHONE else a.email, "State": state(a),
                        **({"Games": games_text(gba.get(a.id))} if kind == "game" and not PHONE else {}),
                        **({} if PHONE else {"Free after": day(a.cool_until)}),
                    } for a in rows])
                    picked_df = st.data_editor(
                        fdf, hide_index=True, width="stretch", key=f"fold_tbl_{kind}_{ref}",
                        disabled=[c for c in fdf.columns if c != "Pick"],
                        column_config={"id": None, "Pick": st.column_config.CheckboxColumn(" ", width=40),
                                       "State": st.column_config.TextColumn(width="small")})
                    chosen = [int(i) for i in picked_df.loc[picked_df["Pick"], "id"]]
                    html(f'<div class="meta">{len(rows):,} accounts. Tick some to change their games.</div>')
                    if chosen:
                        with st.container(border=True):
                            html(f'<div class="eyebrow">{len(chosen)} selected</div>')
                            ch_games = st.multiselect("Games", GAME_NAMES, key=f"bulk_games_{kind}_{ref}",
                                                      accept_new_options=True, label_visibility="collapsed",
                                                      placeholder="Games to add or remove")
                            a1, a2, a3 = st.columns(3)
                            if a1.button("Add games", disabled=not ch_games, width="stretch"):
                                for name in ch_games:
                                    G.add_to_game(S, G.get_or_create(S, name), chosen)
                                S.commit()
                                st.toast(f"Added {', '.join(ch_games)} to {len(chosen)} account(s).")
                                st.rerun()
                            if a2.button("Remove games", disabled=not ch_games, width="stretch"):
                                for name in ch_games:
                                    g = GAME_BY_NAME.get(name)
                                    if g:
                                        G.remove_from_game(S, g, chosen)
                                S.commit()
                                st.toast(f"Removed {', '.join(ch_games)} from {len(chosen)} account(s).")
                                st.rerun()
                            if kind == "game" and a3.button("Take out of folder", width="stretch"):
                                G.remove_from_game(S, game, chosen)
                                S.commit()
                                st.rerun()

                with st.expander("Make new emails for this folder"):
                    folder_games = [game.name] if kind == "game" else list(match["names"] if match else [])
                    g1, g2 = st.columns([1, 2], vertical_alignment="bottom")
                    n_new = g1.number_input("How many", min_value=1, max_value=500, value=10, key=f"fold_gen_n_{kind}_{ref}")
                    if g2.button(f"Make {int(n_new)} emails tagged {games_text(folder_games)}", key=f"fold_gen_{kind}_{ref}"):
                        made = generate(S, n_new, DOMAIN, "", "", 8)
                        new_ids = [i for (i,) in S.query(Address.id).filter(Address.email.in_(made))]
                        for name in folder_games:
                            G.add_to_game(S, G.get_or_create(S, name), new_ids)
                        S.commit()
                        st.toast(f"{len(made)} emails made. Set them up in the Set up tab.")
                        st.rerun()

# ---------- set up ----------

with tab_setup:
    if showing(tab_setup):
        if not VAULT.ready:
            vault_setup_notice()
        else:
            f1, f2 = st.columns([1, 2])
            su_game = f1.selectbox("Game", ["Any game"] + GAME_NAMES, key="setup_game", label_visibility="collapsed")
            uq = S.query(Address).filter(Address.status == "available", NOT_SET_UP)
            if su_game != "Any game":
                uq = uq.filter(Address.id.in_(ids_with_games([su_game])))
            pool = uq.order_by(Address.id).limit(200).all()
            if not pool:
                html('<div class="empty">Every email is set up. Make more in the Add tab.</div>')
            else:
                ids = [a.id for a in pool]
                if st.session_state.get("setup_id") not in ids:
                    st.session_state.setup_id = ids[0]
                cur = next(a for a in pool if a.id == st.session_state.setup_id)
                html(f'<div class="meta" style="padding-top:8px">{uq.count():,} emails waiting to be set up</div>', f2)

                pw_key = f"setup_pw_{cur.id}"
                if pw_key not in st.session_state:
                    st.session_state[pw_key] = new_password()

                left, right = st.columns([1.1, 1], gap="large")
                with left:
                    with st.container(border=True):
                        html('<div class="eyebrow">1 &nbsp; Email</div>')
                        st.code(cur.email, language=None)

                        html('<div class="eyebrow" style="margin-top:12px">2 &nbsp; Password</div>')
                        st.code(st.session_state[pw_key], language=None)
                        p1, p2 = st.columns([1, 2])
                        if p1.button("New password", key=f"regen_{cur.id}"):
                            st.session_state[pw_key] = new_password()
                            st.rerun()
                        with p2.popover("Type my own", width="stretch"):
                            own = st.text_input("Your password", key=f"own_pw_{cur.id}",
                                                placeholder="At least 8 characters, letters and numbers")
                            ok_own = len(own) >= 8 and any(c.isalpha() for c in own) and any(c.isdigit() for c in own)
                            if own and not ok_own:
                                html('<div class="meta" style="color:#b45309">PSN needs at least 8 characters with '
                                     'letters and numbers.</div>')
                            if st.button("Use this password", key=f"use_own_{cur.id}", disabled=not ok_own):
                                st.session_state[pw_key] = own
                                st.rerun()

                        html('<div class="eyebrow" style="margin-top:12px">3 &nbsp; Games on this account</div>')
                        cur_games = G.games_by_account(S, [cur.id]).get(cur.id, [])
                        su_games = st.multiselect("Games", GAME_NAMES, default=cur_games, key=f"games_{cur.id}",
                                                  accept_new_options=True, label_visibility="collapsed",
                                                  placeholder="Pick games, or type a new one and press Enter")

                        html('<div class="eyebrow" style="margin-top:12px">4 &nbsp; Online ID</div>')
                        psn_id = st.text_input("Online ID", key=f"psn_{cur.id}", placeholder="Optional",
                                               label_visibility="collapsed", max_chars=16)

                        html('<div class="eyebrow" style="margin-top:12px">5 &nbsp; 2 step key</div>')
                        raw_key = st.text_input("2 step key", key=f"totp_{cur.id}", label_visibility="collapsed",
                                                placeholder="Paste the key shown under the QR code",
                                                type="password")
                        key = clean_totp(raw_key)
                        if raw_key and not key:
                            st.warning("That doesn't look like a 2 step key. Copy the letters under the QR code.")
                        if key:
                            live_totp(key, "Type this code on PlayStation to finish 2 step setup")

                        html('<div class="eyebrow" style="margin-top:12px">6 &nbsp; Backup codes (optional)</div>')
                        su_shot = st.file_uploader("Backup codes screenshot", type=["png", "jpg", "jpeg", "webp"],
                                                   key=f"su_shot_{cur.id}", label_visibility="collapsed")
                        su_typed = st.text_input("Backup codes", key=f"su_codes_{cur.id}", label_visibility="collapsed",
                                                 placeholder="Or type the codes, separated by spaces")
                        su_codes = OCR.parse_typed_codes(su_typed)
                        if su_shot and not su_codes:
                            cache = st.session_state.setdefault("su_ocr", {})
                            if su_shot.file_id not in cache:
                                with st.spinner("Reading the codes"):
                                    try:
                                        cache[su_shot.file_id] = OCR.read_backup_codes(su_shot.getvalue())
                                    except Exception:
                                        cache[su_shot.file_id] = []
                            read = cache[su_shot.file_id]
                            su_codes = [c["code"] for c in read]
                            unsure = [c["code"] for c in read if not c["sure"]]
                            if su_codes:
                                html(f'<div class="meta">Read {len(su_codes)} codes: <code>{e(" ".join(su_codes))}</code>'
                                     + (f'<br><span style="color:#b45309">Check these against the screenshot: '
                                        f'{e(", ".join(unsure))}. If one is wrong, type all the codes above instead.</span>'
                                        if unsure else "") + '</div>')
                            else:
                                st.warning("No codes found in that screenshot. Type them above.")

                        st.write("")
                        b1, b2 = st.columns([1.3, 1])
                        if b1.button("Save account", type="primary", width="stretch", key=f"save_{cur.id}"):
                            cur.password_enc = VAULT.lock(st.session_state[pw_key])
                            cur.totp_enc = VAULT.lock(key) if key else ""
                            cur.psn_id = (psn_id or "").strip()[:40]
                            cur.account_created_at = utcnow()
                            G.set_games(S, cur, su_games)
                            if su_codes:
                                BC.set_codes(S, VAULT, cur, su_codes)
                            st.session_state.pop("key_check", None)
                            S.commit()
                            for k in (pw_key, f"psn_{cur.id}", f"totp_{cur.id}", f"games_{cur.id}", "setup_id"):
                                st.session_state.pop(k, None)
                            st.toast(f"{cur.email} saved. It is ready to sell"
                                     + ("." if key else ", but has no 2 step key."))
                            st.rerun()
                        if b2.button("Skip this email", width="stretch", key=f"skip_{cur.id}"):
                            later = [i for i in ids if i > cur.id] or ids
                            st.session_state.setup_id = later[0]
                            st.rerun()

                with right:
                    html('<div class="eyebrow">On PlayStation</div>')
                    html('<div class="meta" style="line-height:1.9">'
                         '1. Start a new account and paste the email and password.<br>'
                         '2. Sony emails a link or code. It shows up below within a minute.<br>'
                         '3. Turn on 2 step verification with an authenticator app.<br>'
                         '4. Copy the key under the QR code into step 5 here.<br>'
                         '5. Type the code the app shows, then press Save account.</div>')
                    st.write("")
                    h1, h2 = st.columns([2, 1], vertical_alignment="center")
                    html('<div class="eyebrow">Mail for this email</div>', h1)
                    if h2.button("Refresh", key="setup_refresh", width="stretch"):
                        with st.spinner("Checking"):
                            sync_and_report(S)
                        st.rerun()
                    recent = mail_for(cur.email, 4)
                    if not recent:
                        html('<div class="empty">Nothing yet. Sony\'s email will appear here.</div>')
                    for m in recent:
                        with st.container(border=True):
                            html(f'<div class="meta"><b>{e(m.subject or "(no subject)")}</b> · {e(short(m.received_at))}</div>')
                            if m.code:
                                st.code(m.code, language=None)
                            with st.expander("Show email"):
                                st.text(VAULT.unlock_text(m.text)[:4000])

# ---------- inbox ----------

with tab_mail:
    if showing(tab_mail):
        f1, f2, f3 = st.columns([3, 1, 1], vertical_alignment="bottom")
        q = f1.text_input("Search", key="q_inbox", placeholder="Search address, sender or subject",
                          label_visibility="collapsed").strip().lower()
        folder = f2.selectbox("Folder", ["All folders"] + IMAP_FOLDERS, label_visibility="collapsed")
        only_codes = f3.toggle("With codes only")
        query = S.query(Message)
        if q:
            like = f"%{q}%"
            query = query.filter(Message.to_addr.like(like) | func.lower(Message.subject).like(like)
                                 | func.lower(Message.from_addr).like(like))
        if only_codes:
            query = query.filter(Message.code != "")
        if folder != "All folders":
            query = query.filter(Message.folder == folder)
        total = query.count()
        rows = query.order_by(Message.received_at.desc()).limit(100).all()

        if not rows:
            html('<div class="empty">No mail yet. Send a test email to any address on your domain, '
                 'then press Check for new mail.</div>')
        elif PHONE:
            message_list(rows, "inbox_list")
            html(f'<div class="meta">{total:,} emails{" · newest 100 shown" if total > 100 else ""}</div>')
        else:
            lcol, rcol = st.columns([1.5, 1], gap="medium")
            with lcol:
                sel = message_table(rows, "inbox_table")
                html(f'<div class="meta">{total:,} emails{" · newest 100 shown" if total > 100 else ""}</div>')
            with rcol:
                if sel:
                    message_view(sel)
                else:
                    html('<div class="empty">Select an email to read it.</div>')

# ---------- accounts ----------

with tab_acc:
    if showing(tab_acc):
        c1, c2, c3, c4 = st.columns([1, 1, 1, 2])
        f_status = c1.selectbox("Status", ["All statuses"] + STATUSES, label_visibility="collapsed",
                                format_func=lambda s: ui.LABELS.get(s, s))
        f_setup = c2.selectbox("Set up", ["Set up or not", "Set up", "Not set up"], label_visibility="collapsed")
        f_games = c3.multiselect("Games", GAME_NAMES, key="acc_games", label_visibility="collapsed",
                                 placeholder="Has games...")
        f_q = c4.text_input("Search", placeholder="Search email or Online ID", label_visibility="collapsed").strip().lower()

        aq = S.query(Address)
        if f_status != "All statuses":
            aq = aq.filter(Address.status == f_status)
        if f_setup == "Set up":
            aq = aq.filter(IS_SET_UP)
        elif f_setup == "Not set up":
            aq = aq.filter(NOT_SET_UP)
        if f_games:
            aq = aq.filter(Address.id.in_(ids_with_games(f_games)))
        if f_q:
            aq = aq.filter(Address.email.like(f"%{f_q}%") | func.lower(Address.psn_id).like(f"%{f_q}%"))
        atotal = aq.count()
        addrs = aq.order_by(Address.id.desc()).limit(500).all()
        counts = dict(S.query(Message.to_addr, func.count()).group_by(Message.to_addr).all())
        acc_games = G.games_by_account(S, [a.id for a in addrs])

        if not addrs:
            html('<div class="empty">Nothing matches. Make addresses in the Add tab.</div>')
        if addrs and PHONE:
            html("".join(
                f'<div class="row" style="display:block"><div class="addr" style="font-size:13px">{e(a.email)}</div>'
                f'<div class="meta">{e(account_state(a))} · {e(games_text(acc_games.get(a.id)))}'
                f'{" · free after " + e(day(a.cool_until)) if a.cool_until else ""}</div></div>'
                for a in addrs[:60]))
            html(f'<div class="meta">{atotal:,} emails{", first 60 shown. Search to narrow it down" if atotal > 60 else ""}. '
                 'Choose one below to see or change it.</div>')
        if addrs and not PHONE:
            df = pd.DataFrame([{
                "id": a.id, "Email": a.email, "Status": a.status, "Set up": a.account_created_at is not None,
                "Games": games_text(acc_games.get(a.id)), "Online ID": a.psn_id or "", "Emails": counts.get(a.email, 0),
                "Used": day(a.delivered_at), "Free after": day(a.cool_until),
                "Cooldown": progress(a) if a.status in COOLING else None, "Note": a.note,
            } for a in addrs])
            edited = st.data_editor(
                df, hide_index=True, width="stretch", key="addr_editor",
                disabled=["id", "Email", "Set up", "Games", "Emails", "Used", "Free after", "Cooldown"],
                column_config={
                    "id": None,
                    "Status": st.column_config.SelectboxColumn(options=STATUSES, required=True, width="small"),
                    "Set up": st.column_config.CheckboxColumn(width="small"),
                    "Cooldown": st.column_config.ProgressColumn(min_value=0, max_value=1, format="percent", width="small"),
                    "Emails": st.column_config.NumberColumn(width="small"),
                })
            b1, b2 = st.columns([1, 4], vertical_alignment="center")
            if b1.button("Save changes", type="primary"):
                by_id = {a.id: a for a in addrs}
                changed = 0
                for (_, old), (_, new) in zip(df.iterrows(), edited.iterrows()):
                    a = by_id[int(new["id"])]
                    if new["Status"] != old["Status"]:
                        set_status(a, new["Status"], MONTHS)
                        changed += 1
                    for col, attr, limit in (("Note", "note", 2000), ("Online ID", "psn_id", 40)):
                        if (new[col] or "") != (old[col] or ""):
                            setattr(a, attr, (new[col] or "").strip()[:limit])
                            changed += 1
                S.commit()
                st.toast(f"Saved {changed} change(s).")
                st.rerun()
            html(f'<div class="meta">{atotal:,} emails{" · newest 500 shown" if atotal > 500 else ""}. '
                 'Edit Status, Online ID or Note in the table, then save. Change games in the details below, '
                 'or for many accounts at once in the Games tab.</div>', b2)

        if addrs:
            st.write("")
            html('<div class="eyebrow">Account details</div>')
            pick = st.selectbox("Open an account", [""] + [a.email for a in addrs], label_visibility="collapsed",
                                format_func=lambda x: x or "Choose an email")
            if pick:
                a = S.query(Address).filter(Address.email == pick).one()
                d1, d2 = st.columns([1, 1.3], gap="large")
                with d1:
                    with st.container(border=True):
                        html(f'<div class="addr">{e(a.email)}</div>')
                        not_set = "" if a.account_created_at else ' &nbsp;<span class="pill folder">Not set up</span>'
                        html(f'<div style="margin:8px 0">{pill(a.status)}{not_set}</div>')
                        html(f'<div class="meta"><b>Games</b> {e(games_text(acc_games.get(a.id)))}'
                             + (f'<br><b>Online ID</b> {e(a.psn_id)}' if a.psn_id else "")
                             + (f'<br><b>Set up</b> {e(day(a.account_created_at))}' if a.account_created_at else "")
                             + (f'<br><b>Used</b> {e(day(a.delivered_at))}' if a.delivered_at else "")
                             + (f'<br><b>Free after</b> {e(day(a.cool_until))}' if a.cool_until else "") + '</div>')
                        if a.status in COOLING and a.cool_until:
                            html(ui.bar(progress(a)))
                            html(f'<div class="meta" style="margin-top:4px">{max(days_left(a), 0)} days left</div>')
                        elif a.status == "pending_deactivation":
                            html('<div class="meta" style="margin-top:8px;color:#92400e">Cooldown is over. '
                                 'Deactivate it on PSN, then set it to Available.</div>')

                        if a.account_created_at and VAULT.ready:
                            pw = VAULT.unlock(a.password_enc)
                            if pw:
                                html('<div class="eyebrow" style="margin-top:12px">Password</div>')
                                if st.toggle("Show password", key=f"show_acc_{a.id}"):
                                    st.code(pw, language=None)
                            k = VAULT.unlock(a.totp_enc)
                            if k:
                                live_totp(k, "2 step code")
                            has_codes = backup_code_box(a, "acc")
                            if not k and not has_codes and a.password_enc:
                                html('<div class="meta" style="margin-top:6px">No 2 step key or backup codes saved.</div>')
                            if has_codes and st.toggle("Show all backup codes", key=f"all_bc_{a.id}"):
                                html("".join(
                                    f'<div class="row"><code>{e(c["code"])}</code><span class="r">'
                                    f'{"used " + e(day(c["used_at"])) if c["used_at"] else "unused"}</span></div>'
                                    for c in BC.all_codes(S, VAULT, a.id)))

                        with st.expander("New backup codes"):
                            html('<div class="meta">Upload the screenshot of the new codes, or type them. '
                                 'This replaces the unused codes; used ones stay in the history.</div>')
                            shot = st.file_uploader("Screenshot", type=["png", "jpg", "jpeg", "webp"],
                                                    key=f"bc_shot_{a.id}", label_visibility="collapsed")
                            typed = st.text_area("Or type the codes", key=f"bc_typed_{a.id}", height=80)
                            if st.button("Save codes", key=f"bc_save_{a.id}", disabled=not (shot or typed.strip())):
                                if not VAULT.ready:
                                    st.error("Add the SECRET_KEY first.")
                                else:
                                    new = OCR.parse_typed_codes(typed)
                                    if shot and not new:
                                        try:
                                            new = [x["code"] for x in OCR.read_backup_codes(shot.getvalue())]
                                        except Exception as ex:
                                            st.error(f"Could not read the screenshot: {ex}")
                                    if new:
                                        BC.set_codes(S, VAULT, a, new)
                                        S.commit()
                                        st.success(f"Saved {len(new)} codes: {', '.join(new)}. Check them against the screenshot.")
                                    else:
                                        st.error("No codes found. Type them in instead.")

                        with st.expander("Edit"):
                            new_status = st.selectbox("Status", STATUSES, index=STATUSES.index(a.status),
                                                      format_func=lambda s: ui.LABELS.get(s, s), key="one_status")
                            used_on = st.date_input("Date it was sold",
                                                    value=(aware(a.delivered_at) or utcnow()).astimezone(LAGOS).date(),
                                                    help="For accounts sold before you started using this app. "
                                                         "The timer counts from this date.")
                            new_games = st.multiselect("Games", GAME_NAMES, default=acc_games.get(a.id, []),
                                                       key=f"acc_games_{a.id}", accept_new_options=True,
                                                       placeholder="Pick games, or type a new one")
                            new_psn = st.text_input("Online ID", value=a.psn_id or "", key=f"acc_psn_{a.id}", max_chars=40)
                            new_note = st.text_input("Note", value=a.note or "", key=f"acc_note_{a.id}")
                            new_pw = st.text_input("Change password", type="password", placeholder="Leave empty to keep")
                            new_key_raw = st.text_input("Change 2 step key", type="password", placeholder="Leave empty to keep")
                            if st.button("Update", type="primary"):
                                start = datetime.combine(used_on, dtime(12), LAGOS).astimezone(timezone.utc)
                                set_status(a, new_status, MONTHS, delivered_on=start if new_status in COOLING else None)
                                G.set_games(S, a, new_games)
                                a.psn_id, a.note = (new_psn or "").strip()[:40], new_note or ""
                                if (new_pw or new_key_raw) and not VAULT.ready:
                                    st.error("Add a SECRET_KEY first (see the Set up tab).")
                                else:
                                    if new_pw:
                                        a.password_enc = VAULT.lock(new_pw)
                                        a.account_created_at = a.account_created_at or utcnow()
                                    if new_key_raw:
                                        k2 = clean_totp(new_key_raw)
                                        if k2:
                                            a.totp_enc = VAULT.lock(k2)
                                        else:
                                            st.error("That 2 step key is not valid, so it was not saved.")
                                    S.commit()
                                    advance(S)
                                    st.rerun()
                        with st.expander("Delete this email"):
                            html('<div class="meta">Removes the email, its saved password and 2 step key, and the app\'s '
                                 'copies of its mail. The emails stay in your inbox. This cannot be undone, '
                                 'so download a backup first if you might need it.</div>')
                            sure = st.checkbox(f"Yes, delete {a.email}", key=f"del_ok_{a.id}")
                            if st.button("Delete", disabled=not sure, key=f"del_{a.id}"):
                                S.query(Message).filter(Message.to_addr == a.email).delete(synchronize_session=False)
                                G.forget_account(S, a.id)
                                BC.forget_account(S, a.id)
                                S.query(Sale).filter(Sale.address_id == a.id).update({Sale.address_id: None})
                                S.delete(a)
                                S.commit()
                                st.toast(f"Deleted {pick}.")
                                st.rerun()
                with d2:
                    acc_sales = S.query(Sale).filter(Sale.address_id == a.id).order_by(Sale.sold_at.desc()).all()
                    if acc_sales:
                        html('<div class="eyebrow">Sold</div>' + "".join(
                            f'<div class="row"><span>{e(x.customer or "Unnamed")}'
                            f'{" · " + e(x.phone) if x.phone else ""}</span>'
                            f'<span class="r">{e(day(x.sold_at))}{" · ₦" + format(x.price, ",") if x.price else ""}</span></div>'
                            for x in acc_sales))
                        st.write("")
                    msgs = mail_for(pick, 50)
                    if not msgs:
                        html('<div class="empty">No email for this address yet.</div>')
                    elif PHONE:
                        message_list(msgs, f"addr_msgs_{a.id}")
                    else:
                        sel = message_table(msgs, f"addr_msgs_{a.id}")
                        if sel:
                            message_view(sel)

# ---------- sales ----------

with tab_sales:
    if showing(tab_sales):
        now_l = datetime.now(LAGOS)
        periods = [("Today", now_l.replace(hour=0, minute=0, second=0, microsecond=0)),
                   ("This week", SL.week_start(now_l)),
                   ("This month", now_l.replace(day=1, hour=0, minute=0, second=0, microsecond=0)),
                   ("All time", datetime(2000, 1, 1, tzinfo=timezone.utc))]
        cells = []
        for name, since in periods:
            n, naira = SL.totals(S, since)
            cells.append(f'<span><b>{n:,}</b>sold {name.lower()} · ₦{naira:,}</span>')
        html('<div class="stats" style="padding-top:6px">' + "".join(cells) + '</div>')

        sq = st.text_input("Search sales", placeholder="Search customer, WhatsApp number or email",
                           label_visibility="collapsed", key="sales_q").strip().lower()
        query = S.query(Sale)
        if sq:
            like = f"%{sq}%"
            conds = [func.lower(Sale.customer).like(like), Sale.email.like(like), func.lower(Sale.games).like(like)]
            ph = SL.clean_phone(sq)
            if len(ph) >= 4:
                conds.append(Sale.phone.like(f"%{ph}%"))
            from sqlalchemy import or_
            query = query.filter(or_(*conds))
        sales_rows = query.order_by(Sale.sold_at.desc()).limit(300).all()

        if not sales_rows:
            html('<div class="empty">No sales yet. Add customer details when you press Mark delivered.</div>')
        else:
            if PHONE:
                html("".join(
                    f'<div class="row" style="display:block"><div style="display:flex;justify-content:space-between">'
                    f'<b style="font-weight:600">{e(x.customer or "Unnamed")}</b>'
                    f'<span>{"₦" + format(x.price, ",") if x.price else ""}</span></div>'
                    f'<div class="meta">{e(local(x.sold_at, "%d %b"))}{" · " + e(x.phone) if x.phone else ""} · '
                    f'{e(x.games or "No games")}<br>{e(x.email)}</div></div>' for x in sales_rows[:50]))
                editor_box = st.expander("Edit or remove sales")
            else:
                editor_box = st.container()
            with editor_box:
                sdf = pd.DataFrame([{
                    "Remove": False, "id": x.id, "Date": local(x.sold_at, "%d %b %Y"), "Customer": x.customer,
                    "WhatsApp": x.phone, "Price (₦)": x.price, "Account": x.email.removesuffix("@" + DOMAIN),
                    "Games": x.games, "Note": x.note,
                } for x in sales_rows])
                sedit = st.data_editor(
                    sdf, hide_index=True, width="stretch", key="sales_editor",
                    disabled=["id", "Date", "Account", "Games"],
                    column_config={"id": None, "Remove": st.column_config.CheckboxColumn(" ", width=40),
                                   "Price (₦)": st.column_config.NumberColumn(min_value=0, step=500, format="localized")})
                b1, b2, b3 = st.columns([1, 1.2, 3], vertical_alignment="center")
                if b1.button("Save changes", type="primary", key="sales_save"):
                    by_id = {x.id: x for x in sales_rows}
                    for _, r in sedit.iterrows():
                        x = by_id[int(r["id"])]
                        x.customer = (r["Customer"] or "").strip()[:120]
                        x.phone = SL.clean_phone(r["WhatsApp"])
                        x.price = int(r["Price (₦)"] or 0)
                        x.note = r["Note"] or ""
                    S.commit()
                    st.toast("Sales saved.")
                    st.rerun()
                to_remove = [int(i) for i in sedit.loc[sedit["Remove"], "id"]]
                if b2.button(f"Remove {len(to_remove)} sale(s)", disabled=not to_remove, key="sales_rm"):
                    S.query(Sale).filter(Sale.id.in_(to_remove)).delete(synchronize_session=False)
                    S.commit()
                    st.toast("Removed. The accounts themselves are unchanged.")
                    st.rerun()
                csv = sdf.drop(columns=["Remove", "id"]).to_csv(index=False)
                b3.download_button("Download as CSV", csv, file_name=f"sales-{now_l:%Y-%m-%d}.csv", mime="text/csv")

            st.write("")
            html('<div class="eyebrow">Customers</div>')
            cust = (S.query(Sale.customer, Sale.phone, func.count(Sale.id), func.coalesce(func.sum(Sale.price), 0),
                            func.max(Sale.sold_at))
                    .filter((Sale.customer != "") | (Sale.phone != ""))
                    .group_by(Sale.customer, Sale.phone)
                    .order_by(func.count(Sale.id).desc(), func.max(Sale.sold_at).desc()).limit(50).all())
            if cust:
                st.dataframe(pd.DataFrame([{"Customer": c or "Unnamed", "WhatsApp": p, "Bought": n,
                                            "Spent (₦)": int(t), "Last": local(l, "%d %b %Y")}
                                           for c, p, n, t, l in cust]),
                             hide_index=True, width="stretch",
                             column_config={"Spent (₦)": st.column_config.NumberColumn(format="localized")})
            else:
                html('<div class="empty">Customers appear here once sales have a name or number.</div>')

# ---------- generate ----------

def add_existing_form():
    if st.session_state.get("add_msg"):
        st.success(st.session_state.pop("add_msg"))
    if not VAULT.ready:
        vault_setup_notice()
        return
    html('<div class="meta" style="margin-bottom:8px">For an account made before you started using the app. '
         'If it was sold already, give the date it was sold so the 6 month timer counts from then.</div>')
    with st.form("add_one", border=True, clear_on_submit=True):
        email = st.text_input("Email", placeholder="name@moskiventures.org or any other email")
        f1, f2 = st.columns(2)
        pw = f1.text_input("Password", type="password")
        psn = f2.text_input("Online ID", placeholder="Optional", max_chars=40)
        key_raw = st.text_input("2 step key", type="password", placeholder="Optional, the key under the QR code")
        games = st.multiselect("Games", GAME_NAMES, accept_new_options=True, placeholder="Pick or type games")
        state = st.radio("Right now it is", ["Ready to sell", "Sold", "Due for deactivation"], horizontal=True)
        s1, s2 = st.columns(2)
        sold_on = s1.date_input("Date it was sold", value=None, help="Leave empty if not sold")
        cust = s2.text_input("Customer", placeholder="Optional")
        s3, s4 = st.columns(2)
        phone = s3.text_input("WhatsApp", placeholder="Optional")
        price = s4.text_input("Price (₦)", placeholder="Optional")
        submitted = st.form_submit_button("Add account", type="primary", width="stretch")
    if submitted:
        row = IM.check_row({"email": email, "password": pw, "two_step_key": key_raw, "online_id": psn,
                            "games": "; ".join(games),
                            "status": {"Ready to sell": "ready", "Sold": "sold"}.get(state, "deactivate"),
                            "sold_on": sold_on.isoformat() if sold_on else "", "customer": cust,
                            "phone": phone, "price": price}, {e for (e,) in S.query(Address.email)})
        if row["errors"]:
            st.error("Not added: " + "; ".join(row["errors"]) + ".")
        else:
            IM.import_rows(S, VAULT, [row], MONTHS)
            advance(S)
            st.session_state.pop("key_check", None)
            st.session_state.add_msg = f"{row['email']} added."
            st.rerun()


def import_many():
    html('<div class="meta" style="margin-bottom:8px">1. Download the template and open it in Google Sheets or Excel. '
         '2. Fill one row per account (separate several games with ;). '
         '3. Download it as CSV and upload it here. You will see a check of every row before anything is saved.</div>')
    if st.session_state.get("import_msg"):
        st.success(st.session_state.pop("import_msg"))
    st.download_button("Download template", IM.TEMPLATE, file_name="moski-accounts-template.csv", mime="text/csv")
    up = st.file_uploader("CSV file", type=["csv"], label_visibility="collapsed",
                          key=f"import_file_{st.session_state.get('import_n', 0)}")
    if not up:
        return
    try:
        text = up.getvalue().decode("utf-8")
    except UnicodeDecodeError:
        text = up.getvalue().decode("latin-1")
    rows = IM.read_csv(text, {e for (e,) in S.query(Address.email)})
    if not rows:
        st.warning("That file has no rows. Check it has the header line from the template.")
        return
    good = [r for r in rows if not r["errors"]]
    bad = [r for r in rows if r["errors"]]
    st.dataframe(pd.DataFrame([{
        "Email": r["email"], "State": {"available": "Ready", "delivered": "Sold",
                                       "pending_deactivation": "Deactivate"}[r["status_code"]],
        "Games": ", ".join(r["games_list"]), "Sold on": r["sold_on"],
        "Password": "yes" if r["password"] else "", "2 step key": "yes" if r["totp"] else "",
        "Problem": "; ".join(r["errors"]),
    } for r in rows]), hide_index=True, width="stretch")
    html(f'<div class="meta">{len(good)} ready to import{f", {len(bad)} will be skipped (see Problem)" if bad else ""}.</div>')
    if good and not VAULT.ready and any(r["password"] or r["totp"] for r in good):
        vault_setup_notice()
        return
    if st.button(f"Import {len(good)} account(s)", type="primary", disabled=not good):
        n = IM.import_rows(S, VAULT, rows, MONTHS)
        advance(S)
        st.session_state.pop("key_check", None)
        st.session_state.import_n = st.session_state.get("import_n", 0) + 1  # clears the uploaded file
        st.session_state.import_msg = (f"Imported {n} account(s). Delete the CSV file from your phone or computer "
                                       "now, because it holds passwords in plain text.")
        st.rerun()


def _wa_store(rows, images):
    st.session_state.wa = {"rows": rows, "images": images, "ocr": {}}


def whatsapp_import():
    if st.session_state.get("wa_msg"):
        st.success(st.session_state.pop("wa_msg"))
    if not VAULT.ready:
        vault_setup_notice()
        return
    html('<div class="meta" style="margin-bottom:8px">In WhatsApp, open the chat with the accounts, tap the name at the '
         'top, then <b>Export chat</b> and choose <b>Include media</b>. Upload the zip here. Each message with an '
         'email, games and password is paired with the screenshot sent right after it, and the backup codes are '
         'read from that screenshot. Nothing is saved until you press Import.</div>')
    src = st.radio("Source", ["Exported chat", "Paste messages and add screenshots"], horizontal=True,
                   label_visibility="collapsed", key="wa_src")
    n = st.session_state.get("wa_n", 0)
    if src == "Exported chat":
        up = st.file_uploader("Exported chat (.zip)", type=["zip", "txt"], key=f"wa_zip_{n}",
                              label_visibility="collapsed")
        if up and st.session_state.get("wa_file") != up.file_id:
            rows, images = WA.read_export(up.getvalue())
            _wa_store(rows, images)
            st.session_state.wa_file = up.file_id
    else:
        txt = st.text_area("Messages", key=f"wa_txt_{n}", height=120,
                           placeholder="Paste the account messages, one account per line")
        shots = st.file_uploader("Screenshots, in the same order", type=["png", "jpg", "jpeg", "webp"],
                                 accept_multiple_files=True, key=f"wa_shots_{n}")
        if st.button("Read these", disabled=not txt.strip()):
            rows, images = WA.read_pasted(txt, [f.getvalue() for f in (shots or [])])
            _wa_store(rows, images)

    state = st.session_state.get("wa")
    if not state:
        return
    rows, images = state["rows"], state["images"]
    if not rows:
        st.warning("No account messages found. Each account message needs an email address in it.")
        return

    mapping = SH.load(S)
    unknown = []
    for r in rows:
        WA.settle_password(r, lambda t: SH.is_games(t, mapping, GAME_NAMES))
        r["games"], r["unknown"] = SH.split(r["games_raw"], mapping, GAME_NAMES)
        if r["unknown"] and r["unknown"] not in unknown:
            unknown.append(r["unknown"])

    with st.expander(f"Game codes{f' · {len(unknown)} not known yet' if unknown else ''}", expanded=bool(unknown)):
        html('<div class="meta">Say what each short code means, once. Combined codes like gwmk11 are split into '
             'known pieces (gw + mk11) automatically. For a code that means several games, separate them with ;</div>')
        code_df = pd.DataFrame([{"Code": k, "Games": v} for k, v in sorted(mapping.items())]
                               + [{"Code": u, "Games": ""} for u in unknown])
        if code_df.empty:
            code_df = pd.DataFrame([{"Code": "", "Games": ""}])
        edited_codes = st.data_editor(code_df, num_rows="dynamic", hide_index=True, width="stretch",
                                      key=f"wa_codes_{len(mapping)}_{len(unknown)}",
                                      column_config={"Code": st.column_config.TextColumn(width="small"),
                                                     "Games": st.column_config.TextColumn(width="large")})
        if st.button("Save game codes"):
            SH.save(S, {r["Code"]: r["Games"] for _, r in edited_codes.iterrows() if r["Code"]})
            st.rerun()
        if unknown:
            html('<div class="meta" style="color:#b45309">Not known yet: ' + ", ".join(e(u) for u in unknown)
                 + '. Either fill in the whole code (gwmk11 = God of War; Mortal Kombat 11), or better, add its '
                 'pieces as separate rows (gw = God of War, mk11 = Mortal Kombat 11). Pieces then work in every '
                 'combination, so gwmkxl or allmk11 are understood too.</div>')

    pending = [r["image"] for r in rows if r["image"] in images and r["image"] not in state["ocr"]]
    if pending:
        if not OCR.available():
            st.warning("Reading screenshots is not available on this server yet. Type the codes in the table instead.")
        elif st.button(f"Read {len(pending)} screenshot(s)", type="primary"):
            bar = st.progress(0.0, text="Reading backup codes")
            for i, name in enumerate(pending):
                try:
                    state["ocr"][name] = OCR.read_backup_codes(images[name])
                except Exception:
                    state["ocr"][name] = []
                bar.progress((i + 1) / len(pending), text=f"Read {i + 1} of {len(pending)}")
            st.rerun()

    names = WA.senders(rows)
    me = None
    if len(names) > 1:
        guess = WA.guess_me(rows)
        me = st.selectbox("Which name in this chat is you?", names, index=names.index(guess), key="wa_me",
                          help="Accounts you sent back in the chat are counted as deactivated.")
    rows = WA.merge(rows, me)
    existing = {x for (x,) in S.query(Address.email)}
    table = []
    for r in rows:
        read = state["ocr"].get(r["image"]) if r["image"] else None
        codes = [c["code"] for c in read] if read else []
        check = []
        if r["email"] in existing:
            check.append("already in the app")
        if r["unknown"]:
            check.append(f'unknown game code "{r["unknown"]}"')
        if len(r.get("password") or "") < 6:
            check.append("password looks too short")
        if r.get("pair_unsure"):
            check.append(r["pair_unsure"] + ", check the codes belong to this account")
        if not r["image"]:
            check.append("no screenshot after this message")
        elif r["image"] not in images:
            check.append("screenshot missing from the export")
        elif read is None:
            check.append("screenshot not read yet")
        else:
            unsure = [c["code"] for c in read if not c["sure"]]
            if len(codes) != 10:
                check.append(f"found {len(codes)} codes, expected 10")
            if unsure:
                check.append("check " + ", ".join(unsure))
        table.append({"Import": r["email"] not in existing, "Email": r["email"],
                      "Due on": local(r["due_at"], "%d %b %Y") if r.get("due_at") else "",
                      "Sent back": local(r["returned_at"], "%d %b %Y") if r.get("returned_at") else "",
                      "Games": ", ".join(r["games"]) if r["games"] else "", "Password": r["password"],
                      "Backup codes": " ".join(codes), "Check": "; ".join(check) or "looks good",
                      "Note": "not used before deactivation" if r.get("note") else "",
                      "State": r["state"], "Sold on": ""})
    html(f'<div class="eyebrow" style="margin-top:14px">{len(rows)} accounts found</div>')
    edited = st.data_editor(
        pd.DataFrame(table), hide_index=True, width="stretch", key=f"wa_table_{n}",
        disabled=["Email", "Due on", "Sent back", "Note", "Check"],
        column_config={"Import": st.column_config.CheckboxColumn(width=60),
                       "State": st.column_config.SelectboxColumn(options=["Ready", "Sold", "Deactivate"], width="small"),
                       "Sold on": st.column_config.TextColumn(help="For sold accounts, e.g. 15/09/2026"),
                       "Check": st.column_config.TextColumn(width="large")})
    html('<div class="meta">The chat is read in order. An account he sent and you have not sent back yet comes in as '
         '<b>Deactivate</b>, due on the day he sent it. An account you sent back comes in as <b>Ready</b>. If an '
         'account went round more than once, only the latest round counts. This works when your reply has the email '
         'in it; if you only replied "done", set the State yourself. Fix anything flagged in Check right in the table: codes, games (separate with commas), password or state. '
         'Untick a row to skip it.</div>')
    unsure = [r for r in rows if r.get("pair_unsure") and r.get("image") in images]
    if unsure:
        with st.expander(f"Check which screenshot went with which account ({len(unsure)})"):
            html('<div class="meta">These came in a batch where the number of screenshots and accounts did not '
                 'match, so one may have shifted. If a screenshot belongs to another account, copy its codes into '
                 'the right row in the table above.</div>')
            cols = st.columns(3)
            for i, r in enumerate(unsure):
                with cols[i % 3]:
                    st.image(images[r["image"]], caption=r["email"], width="stretch")
    chosen = edited[edited["Import"]]
    if st.button(f"Import {len(chosen)} account(s)", type="primary", disabled=chosen.empty):
        done, problems = 0, []
        taken = {x for (x,) in S.query(Address.email)}
        sent = {r["email"]: r.get("due_at") for r in rows}
        for _, r in chosen.iterrows():
            row = IM.check_row({"email": r["Email"], "password": r["Password"], "games": r["Games"].replace(",", ";"),
                                "status": {"Ready": "ready", "Sold": "sold"}.get(r["State"], "deactivate"),
                                "sold_on": r["Sold on"], "note": r["Note"]}, taken)
            if row["errors"]:
                problems.append(f'{r["Email"]}: {"; ".join(row["errors"])}')
                continue
            if r["State"] == "Deactivate" and not row["sold_at"] and sent.get(row["email"]):
                row["due_at"] = sent[row["email"]].astimezone(timezone.utc)
            acc = IM.add_account(S, VAULT, row, MONTHS)
            codes = OCR.parse_typed_codes(r["Backup codes"])
            if codes:
                BC.set_codes(S, VAULT, acc, codes)
            taken.add(row["email"])
            done += 1
        S.commit()
        advance(S)
        st.session_state.pop("key_check", None)
        st.session_state.pop("wa", None)
        st.session_state.wa_n = n + 1
        st.session_state.wa_msg = (f"Imported {done} account(s)." + (" Skipped: " + " | ".join(problems) if problems else "")
                                   + " Download a backup now.")
        st.rerun()


def gauth_import():
    if st.session_state.get("ga_msg"):
        st.success(st.session_state.pop("ga_msg"))
    if not VAULT.ready:
        vault_setup_notice()
        return
    html('<div class="meta" style="margin-bottom:8px">On the iPhone with the accounts: open Google Authenticator, '
         'tap the menu, then <b>Transfer accounts</b> and <b>Export accounts</b>. Tick the PlayStation accounts and '
         'tap Next. Screenshot every QR code it shows (it says 1 of 3, 2 of 3 and so on) and upload them all here. '
         'Each key is matched to its account by email. Delete the screenshots afterwards: they unlock every '
         'account in them.</div>')
    n = st.session_state.get("ga_n", 0)
    shots = st.file_uploader("Export QR screenshots", type=["png", "jpg", "jpeg", "webp", "heic"],
                             accept_multiple_files=True, key=f"ga_up_{n}", label_visibility="collapsed")
    if not shots:
        return
    cache = st.session_state.setdefault("ga_cache", {})
    entries, batches, no_qr = {}, set(), []
    for f in shots:
        if f.file_id not in cache:
            try:
                cache[f.file_id] = GA.read_image(f.getvalue())
            except Exception:
                cache[f.file_id] = {"entries": [], "batches": [], "qr_found": False}
        r = cache[f.file_id]
        if not r["qr_found"]:
            no_qr.append(f.name)
        batches.update(r["batches"])
        for en in r["entries"]:
            entries.setdefault(en["secret"], en)
    if no_qr:
        st.warning("No QR code found in: " + ", ".join(no_qr) + ". If these came through WhatsApp, it shrinks pictures: "
                   "send them as a Document instead (attach, Document, pick the screenshot), or AirDrop them. On the "
                   "export screen, tick fewer accounts at a time (5 or so) so each QR code is less crowded. A photo "
                   "of the screen taken with another phone also works if it is sharp and straight on.")
    if batches:
        size = max(b[1] for b in batches)
        missing = [str(i + 1) for i in range(size) if i not in {b[0] for b in batches}]
        if missing:
            st.warning(f"Export has {size} QR codes and {', '.join(missing)} of {size} "
                       f"{'is' if len(missing) == 1 else 'are'} missing. Add those screenshots too.")
    if not entries:
        return

    by_email = {a.email: a for a in S.query(Address).filter(Address.email.in_([x["email"] for x in entries.values() if x["email"]]))}
    table = []
    for en in entries.values():
        acc = by_email.get(en["email"])
        saved = VAULT.unlock(acc.totp_enc) if acc else ""
        if not en["usable"]:
            note, default = f'not a 6 digit time code ({en["type"]}, {en["algorithm"]}, {en["digits"]} digits)', False
        elif not en["email"]:
            note, default = "no email in its name", False
        elif not acc:
            note, default = "not in the app", False
        elif saved == en["secret"]:
            note, default = "already saved", False
        elif saved:
            note, default = "replaces a different saved key", False
        else:
            note, default = "ready", True
        table.append({"Save": default, "secret": en["secret"], "Email": en["email"] or "",
                      "Name in Authenticator": en["name"], "Code now": live_code(en["secret"])[0] if en["usable"] else "",
                      "Note": note})
    html(f'<div class="eyebrow" style="margin-top:12px">{len(table)} keys found</div>')
    edited = st.data_editor(pd.DataFrame(table), hide_index=True, width="stretch", key=f"ga_tbl_{n}",
                            disabled=["Email", "Name in Authenticator", "Code now", "Note"],
                            column_config={"secret": None, "Save": st.column_config.CheckboxColumn(width=60)})
    html('<div class="meta">"Code now" should match the code Google Authenticator shows for that account '
         'right now. That proves the key was read correctly.</div>')
    add_missing = st.checkbox("Also add the accounts that are not in the app yet (without password or games)",
                              key=f"ga_add_{n}")
    chosen = edited[edited["Save"] | (add_missing & (edited["Note"] == "not in the app"))]
    if st.button(f"Save {len(chosen)} key(s)", type="primary", disabled=chosen.empty):
        saved_n = 0
        for _, r in chosen.iterrows():
            if not r["Email"]:
                continue
            acc = S.query(Address).filter(Address.email == r["Email"]).first()
            if not acc:
                acc = Address(email=r["Email"], account_created_at=utcnow())
                S.add(acc)
                S.flush()
            acc.totp_enc = VAULT.lock(r["secret"])
            acc.account_created_at = acc.account_created_at or utcnow()
            saved_n += 1
        S.commit()
        st.session_state.pop("key_check", None)
        st.session_state.pop("ga_cache", None)
        st.session_state.ga_n = n + 1
        st.session_state.ga_msg = (f"Saved {saved_n} key(s). These accounts now show a live 2 step code. "
                                   "Delete the export screenshots from the phone.")
        st.rerun()


with tab_gen:
    if showing(tab_gen):
        add_mode = st.segmented_control("Add", ["Make new emails", "From WhatsApp", "From Google Authenticator",
                                                "Add one existing account", "Import many"],
                                        default="Make new emails", key="add_mode",
                                        label_visibility="collapsed") or "Make new emails"
    if showing(tab_gen) and add_mode == "Add one existing account":
        add_existing_form()
    elif showing(tab_gen) and add_mode == "From WhatsApp":
        whatsapp_import()
    elif showing(tab_gen) and add_mode == "From Google Authenticator":
        gauth_import()
    elif showing(tab_gen) and add_mode == "Import many":
        import_many()
    elif showing(tab_gen):
        g_left, g_right = st.columns([1, 1.2], gap="large")
        with g_left:
            with st.form("gen", border=True):
                count = st.number_input("How many", min_value=1, max_value=2000, value=50)
                gen_games = st.multiselect("Games", GAME_NAMES, accept_new_options=True,
                                           placeholder="Games these accounts will hold (optional)")
                prefix = st.text_input("Prefix", placeholder="fc26  (optional)")
                length = st.selectbox("Random part", [8, 6],
                                      format_func=lambda n: f"{n} characters" + (", recommended" if n == 8 else ""))
                go = st.form_submit_button("Generate addresses", type="primary", width="stretch")
            html(f'<div class="meta">Example: <span class="addr" style="font-size:13px">'
                 f'fc26k7m2x9qp@{e(DOMAIN)}</span></div>')
        if go:
            made = generate(S, count, DOMAIN, prefix, "", length)
            new_ids = [i for (i,) in S.query(Address.id).filter(Address.email.in_(made))]
            for name in gen_games:
                G.add_to_game(S, G.get_or_create(S, name), new_ids)
            S.commit()
            st.session_state.last_batch = made
            st.session_state.last_label = "; ".join(gen_games)
            st.rerun()  # reload so the other tabs show the new batch
        with g_right:
            batch = st.session_state.get("last_batch")
            if batch:
                st.success(f"{len(batch)} addresses created. Set them up in the Set up tab.")
                st.code("\n".join(batch), language=None)
                csv = "email,games,status\n" + "\n".join(
                    f"{x},\"{st.session_state.get('last_label', '')}\",available" for x in batch)
                st.download_button("Download CSV", csv, file_name="addresses.csv", mime="text/csv")
            else:
                html('<div class="empty">New addresses will be listed here, ready to copy.</div>')

# ---------- storage ----------

def _mark_backup():
    s2 = factory()()
    set_meta(s2, "last_backup", str(time.time()))
    s2.commit()
    s2.close()


with tab_store:
    if showing(tab_store):
        shared = other_tables(S)
        if shared:
            st.warning("This database also holds another app's tables (" + ", ".join(shared[:6])
                       + (", ..." if len(shared) > 6 else "") + "). Give Moski Mail its own Neon database "
                       "so the two apps cannot affect each other, then restore a backup into it.")
        k_left, k_right = st.columns([1, 1], gap="large")
        with k_left:
            html('<div class="eyebrow">Download a backup</div>')
            with st.container(border=True):
                html('<div class="meta">One locked file with every account, password and 2 step key. '
                     'It opens with the password you choose here, even if the app or SECRET_KEY is lost. '
                     'Keep it in Google Drive or on your laptop, and download a fresh one every week.</div>')
                bpw = st.text_input("Backup password", type="password", key="bk_pw",
                                    placeholder="At least 10 characters. Write it down.")
                if st.button("Prepare backup", type="primary"):
                    if not VAULT.ready and S.query(Address).filter(Address.password_enc != "").count():
                        st.error("Add the SECRET_KEY first, so saved passwords can be read into the backup.")
                    else:
                        try:
                            st.session_state.bk_file = make_backup(S, VAULT, bpw)
                        except BackupError as ex:
                            st.error(str(ex))
                if st.session_state.get("bk_file"):
                    st.download_button("Download backup file", st.session_state.bk_file, type="primary",
                                       file_name=f"moski-mail-backup-{datetime.now(LAGOS):%Y-%m-%d}.mbk",
                                       mime="application/octet-stream", on_click=_mark_backup)
                html(f'<div class="meta" style="margin-top:6px">Last backup: '
                     f'{e(local(datetime.fromtimestamp(last_backup, timezone.utc))) if last_backup else "never"}</div>')
        with k_right:
            html('<div class="eyebrow">Restore from a backup</div>')
            with st.container(border=True):
                up = st.file_uploader("Backup file", type=["mbk"], label_visibility="collapsed")
                rpw = st.text_input("Password for this backup", type="password", key="rs_pw")
                mode = st.radio("If an account already exists", ["Keep what is in the app", "Replace it with the backup"],
                                horizontal=False)
                if st.button("Restore", disabled=up is None):
                    try:
                        data = read_backup(up.getvalue(), rpw)
                        added, updated, skipped = restore(S, VAULT, data, overwrite=mode.startswith("Replace"))
                        st.session_state.pop("key_check", None)
                        st.success(f"Restored. {added} added, {updated} replaced, {skipped} kept as they were.")
                    except BackupError as ex:
                        st.error(str(ex))

        st.write("")
        n_msgs = S.query(func.count(Message.id)).scalar()
        n_addr = S.query(func.count(Address.id)).scalar()
        size = storage_info(S)
        s_left, s_right = st.columns([1, 1], gap="large")
        with s_left:
            html('<div class="eyebrow">Database</div>')
            with st.container(border=True):
                rows_html = (f'<div class="row"><span>Saved emails</span><span>{n_msgs:,}</span></div>'
                             f'<div class="row"><span>Addresses</span><span>{n_addr:,}</span></div>')
                if size is not None:
                    rows_html += f'<div class="row"><span>Size</span><span>{size / 1024 ** 2:.1f} MB of 1,024 MB</span></div>'
                html(rows_html)
                if size is not None:
                    html(ui.bar(size / FREE_DB_BYTES))
                    if n_msgs:
                        room = max(FREE_DB_BYTES - size, 0) / (size / n_msgs)
                        html(f'<div class="meta" style="margin-top:8px">Room for about {int(room):,} more emails '
                             'at your current average. Another app on the same Neon project shares this space.</div>')
            html('<div class="meta" style="margin-top:10px">The app keeps a copy of each email\'s text and code. '
                 f'The original always stays in your Private Email inbox. Email copies, passwords and 2 step keys are '
                 f'stored encrypted{f", and copies older than {RETENTION_DAYS} days are removed automatically" if RETENTION_DAYS else ""}.</div>')
        with s_right:
            html('<div class="eyebrow">Clean up</div>')
            with st.container(border=True):
                keep_days = st.number_input("Delete copies older than (days)", min_value=7, value=14, step=1)
                keep_codes = st.checkbox("Keep emails that contain a code", value=True)
                old_q = S.query(Message).filter(Message.received_at < utcnow() - timedelta(days=int(keep_days)))
                if keep_codes:
                    old_q = old_q.filter(Message.code == "")
                n_old = old_q.count()
                html(f'<div class="meta">{n_old:,} copies match. Your inbox is not touched.</div>')
                st.write("")
                if st.button(f"Delete {n_old:,} copies", disabled=n_old == 0):
                    old_q.delete(synchronize_session=False)
                    S.commit()
                    st.toast(f"Deleted {n_old:,} copies.")
                    st.rerun()
