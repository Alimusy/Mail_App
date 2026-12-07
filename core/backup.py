"""Password protected backup of every account, readable even if SECRET_KEY is lost."""
import base64
import json
import os
from datetime import datetime, timezone

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from .accounts import Vault
from .db import Address, BackupCode, Sale, get_meta, set_meta
from . import games as G

ITERATIONS = 390_000
FIELDS = ["email", "label", "status", "note", "psn_id"]
DATES = ["created_at", "status_changed_at", "delivered_at", "cool_until", "account_created_at"]
MIN_PASSWORD = 10


class BackupError(Exception):
    pass


def _key(password: str, salt: bytes, iterations: int) -> bytes:
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=iterations)
    return base64.urlsafe_b64encode(kdf.derive(password.encode()))


def make_backup(session, vault: Vault, password: str) -> bytes:
    if len(password) < MIN_PASSWORD:
        raise BackupError(f"Use a backup password of at least {MIN_PASSWORD} characters.")
    rows = []
    gba = G.games_by_account(session)
    for a in session.query(Address).order_by(Address.id).all():
        r = {f: getattr(a, f) or "" for f in FIELDS}
        r.update({d: (getattr(a, d).isoformat() if getattr(a, d) else None) for d in DATES})
        # Stored decrypted inside the backup, so it can be restored with any SECRET_KEY.
        r["password"] = vault.unlock(a.password_enc)
        r["totp"] = vault.unlock(a.totp_enc)
        r["games"] = gba.get(a.id, [])
        r["backup_codes"] = [{"code": vault.unlock(c.code_enc), "used_at": c.used_at.isoformat() if c.used_at else None}
                             for c in session.query(BackupCode).filter(BackupCode.address_id == a.id)
                             .order_by(BackupCode.position, BackupCode.id)]
        rows.append(r)
    sales = [{"email": x.email, "games": x.games, "customer": x.customer, "phone": x.phone, "price": x.price,
              "note": x.note, "sold_at": x.sold_at.isoformat() if x.sold_at else None}
             for x in session.query(Sale).order_by(Sale.id).all()]
    payload = json.dumps({"made": datetime.now(timezone.utc).isoformat(), "accounts": rows,
                          "sales": sales, "game_shorthand": get_meta(session, "game_shorthand", "{}")}).encode()
    salt = os.urandom(16)
    token = Fernet(_key(password, salt, ITERATIONS)).encrypt(payload)
    return json.dumps({"app": "moski-mail", "v": 1, "iter": ITERATIONS,
                       "salt": base64.b64encode(salt).decode(), "data": token.decode()}).encode()


def read_backup(blob: bytes, password: str) -> dict:
    try:
        outer = json.loads(blob)
        assert outer.get("app") == "moski-mail"
        salt = base64.b64decode(outer["salt"])
        key = _key(password, salt, int(outer["iter"]))
        return json.loads(Fernet(key).decrypt(outer["data"].encode()))
    except InvalidToken:
        raise BackupError("Wrong backup password.")
    except Exception:
        raise BackupError("This is not a Moski Mail backup file.")


def restore(session, vault: Vault, data: dict, overwrite: bool = False) -> tuple[int, int, int]:
    """Returns (added, updated, skipped)."""
    added = updated = skipped = 0
    for r in data.get("accounts", []):
        email = (r.get("email") or "").lower().strip()
        if not email:
            continue
        a = session.query(Address).filter(Address.email == email).first()
        if a and not overwrite:
            skipped += 1
            continue
        if not a:
            a = Address(email=email)
            session.add(a)
            added += 1
        else:
            updated += 1
        for f in FIELDS[1:]:
            setattr(a, f, r.get(f) or ("available" if f == "status" else ""))
        for d in DATES:
            v = r.get(d)
            setattr(a, d, datetime.fromisoformat(v) if v else None)
        if r.get("password") or r.get("totp"):
            if not vault.ready:
                raise BackupError("Add a SECRET_KEY before restoring accounts with passwords.")
            a.password_enc = vault.lock(r.get("password") or "")
            a.totp_enc = vault.lock(r.get("totp") or "")
        session.flush()
        if r.get("games") is not None:
            G.set_games(session, a, r["games"])
        if r.get("backup_codes"):
            if not vault.ready:
                raise BackupError("Add a SECRET_KEY before restoring backup codes.")
            session.query(BackupCode).filter(BackupCode.address_id == a.id).delete()
            for i, c in enumerate(r["backup_codes"]):
                session.add(BackupCode(address_id=a.id, position=i, code_enc=vault.lock(c["code"]),
                                       used_at=datetime.fromisoformat(c["used_at"]) if c.get("used_at") else None))
    if data.get("game_shorthand") and get_meta(session, "game_shorthand", "{}") in ("", "{}"):
        set_meta(session, "game_shorthand", data["game_shorthand"])
    session.commit()
    _restore_sales(session, data.get("sales", []))
    return added, updated, skipped


def _restore_sales(session, sales):
    """Add sales the database does not have yet (matched on account email and time of sale)."""
    have = {(x.email, x.sold_at.replace(tzinfo=None).isoformat(timespec="seconds") if x.sold_at else None)
            for x in session.query(Sale)}
    ids = dict(session.query(Address.email, Address.id).all())
    for r in sales:
        when = datetime.fromisoformat(r["sold_at"]) if r.get("sold_at") else None
        key = (r.get("email", ""), when.replace(tzinfo=None).isoformat(timespec="seconds") if when else None)
        if key in have:
            continue
        session.add(Sale(address_id=ids.get(r.get("email")), email=r.get("email", ""), games=r.get("games", ""),
                         customer=r.get("customer", ""), phone=r.get("phone", ""), price=int(r.get("price") or 0),
                         note=r.get("note", ""), sold_at=when))
        have.add(key)
    session.commit()
