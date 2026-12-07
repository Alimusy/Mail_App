"""Bring accounts that already exist (made before the app) into the system."""
import csv
import io
import re
from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

from .accounts import clean_totp
from .db import Address, utcnow
from . import games as G
from .lifecycle import add_months, set_status
from .sales import clean_phone, parse_price, record_sale

LAGOS = ZoneInfo("Africa/Lagos")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
COLUMNS = ["email", "password", "two_step_key", "online_id", "games", "status", "sold_on",
           "customer", "phone", "price", "note"]
STATUS_WORDS = {
    "ready": "available", "available": "available", "": "available", "unsold": "available",
    "sold": "delivered", "delivered": "delivered", "cooling": "delivered", "used": "delivered",
    "deactivate": "pending_deactivation", "pending": "pending_deactivation",
    "pending deactivation": "pending_deactivation", "pending_deactivation": "pending_deactivation",
}

TEMPLATE = (",".join(COLUMNS) + "\n"
            "fc26abcd@moskiventures.org,Pass1234word,JBSW Y3DP EHPK 3PXP,KingTobi,EA FC 26; GTA V,ready,,,,,\n"
            "gta5wxyz@gmail.com,Another9pass,,,GTA V,sold,2026-09-15,Ada,08031234567,15000,sold on WhatsApp\n")


def parse_date(raw: str):
    raw = (raw or "").strip()
    if not raw:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d/%m/%y", "%d %b %Y", "%d %B %Y"):
        try:
            d = datetime.strptime(raw, fmt).date()
            return datetime.combine(d, time(12), LAGOS).astimezone(timezone.utc)
        except ValueError:
            pass
    return "bad"


def check_row(r: dict, existing: set) -> dict:
    """Clean one row and list what is wrong with it."""
    out = {k: (r.get(k) or "").strip() for k in COLUMNS}
    out["email"] = out["email"].lower()
    errors = []
    if not EMAIL_RE.match(out["email"]):
        errors.append("email is missing or not valid")
    elif out["email"] in existing:
        errors.append("already in the app")
    status = STATUS_WORDS.get(out["status"].lower())
    if status is None:
        errors.append(f'status "{out["status"]}" not understood (use ready, sold or deactivate)')
    out["status_code"] = status or "available"
    key = clean_totp(out["two_step_key"]) if out["two_step_key"] else ""
    if out["two_step_key"] and not key:
        errors.append("2 step key is not valid")
    out["totp"] = key
    when = parse_date(out["sold_on"])
    if when == "bad":
        errors.append('sold_on date not understood (use 2026-09-15 or 15/09/2026)')
        when = None
    out["sold_at"] = when
    out["games_list"] = [g for g in (x.strip() for x in re.split(r"[;|]", out["games"])) if g]
    out["errors"] = errors
    return out


def read_csv(text: str, existing: set) -> list[dict]:
    text = text.lstrip("﻿")  # Excel adds this mark at the start
    reader = csv.DictReader(io.StringIO(text))
    reader.fieldnames = [re.sub(r"\s+", "_", (f or "").strip().lower()) for f in (reader.fieldnames or [])]
    rows, seen = [], set(existing)
    for r in reader:
        if not any((v or "").strip() for v in r.values()):
            continue
        row = check_row(r, seen)
        if not row["errors"]:
            seen.add(row["email"])
        rows.append(row)
    return rows


def add_account(s, vault, row: dict, months: int = 6) -> Address:
    """Create one account from a checked row. The caller commits."""
    a = Address(email=row["email"], psn_id=row.get("online_id", "")[:40], note=row.get("note", ""),
                account_created_at=utcnow())
    if row.get("password"):
        a.password_enc = vault.lock(row["password"])
    if row.get("totp"):
        a.totp_enc = vault.lock(row["totp"])
    s.add(a)
    s.flush()
    G.set_games(s, a, row.get("games_list", []))
    status = row.get("status_code", "available")
    if status == "delivered":
        when = row.get("sold_at") or utcnow()
        set_status(a, "delivered", months, delivered_on=when)
        if row.get("customer") or row.get("phone") or row.get("price"):
            record_sale(s, a, row.get("games_list", []), row.get("customer", ""), clean_phone(row.get("phone", "")),
                        parse_price(row.get("price", "")), "", when=when)
    elif status == "pending_deactivation":
        due = row.get("due_at")
        if row.get("sold_at"):
            set_status(a, "delivered", months, delivered_on=row["sold_at"])
        elif due:  # only the due date is known: the sale was `months` before it
            set_status(a, "delivered", months, delivered_on=add_months(due, -months))
            a.cool_until = due  # exactly the day it became due
        else:
            set_status(a, "delivered", months, delivered_on=utcnow())
        a.status = "pending_deactivation"
    return a


def import_rows(s, vault, rows: list[dict], months: int = 6) -> int:
    ok = [r for r in rows if not r["errors"]]
    if any(r.get("password") or r.get("totp") for r in ok) and not vault.ready:
        raise RuntimeError("Add the SECRET_KEY first, so passwords can be stored encrypted.")
    for r in ok:
        add_account(s, vault, r, months)
    s.commit()
    return len(ok)
