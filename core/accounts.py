"""PSN account details: password generation, encrypted storage, live 2FA codes."""
import secrets
import string
import time
from urllib.parse import parse_qs, unquote, urlparse

import pyotp
from cryptography.fernet import Fernet, InvalidToken

# Letters and digits only: accepted everywhere, easy to paste, no confusing 0/O or 1/l/I.
_LOWER = "abcdefghjkmnpqrstuvwxyz"
_UPPER = "ABCDEFGHJKLMNPQRSTUVWXYZ"
_DIGITS = "23456789"


def new_password(length: int = 14) -> str:
    """Random password with at least one lower case letter, upper case letter and digit."""
    pool = _LOWER + _UPPER + _DIGITS
    while True:
        pw = "".join(secrets.choice(pool) for _ in range(length))
        if (any(c in _LOWER for c in pw) and any(c in _UPPER for c in pw)
                and sum(c in _DIGITS for c in pw) >= 2):
            return pw


def new_key() -> str:
    return Fernet.generate_key().decode()


class Vault:
    """Encrypts and decrypts secrets with the app's SECRET_KEY."""

    def __init__(self, key: str):
        self.f = Fernet(key.strip().encode()) if key else None

    @property
    def ready(self) -> bool:
        return self.f is not None

    def lock(self, value: str) -> str:
        if not value:
            return ""
        if not self.f:
            raise RuntimeError("SECRET_KEY is not set")
        return self.f.encrypt(value.encode()).decode()

    def lock_text(self, value: str) -> str:
        """For email copies: encrypt when a key is set, otherwise store as is."""
        if not value or not self.f:
            return value or ""
        return "enc:" + self.f.encrypt(value.encode()).decode()

    def unlock_text(self, value: str) -> str:
        if not value or not value.startswith("enc:"):
            return value or ""
        return self.unlock(value[4:]) or "(this email was encrypted with a different SECRET_KEY)"

    def can_read(self, token: str) -> bool:
        if not token or not self.f:
            return False
        try:
            self.f.decrypt(token.encode())
            return True
        except InvalidToken:
            return False

    def unlock(self, token: str) -> str:
        if not token or not self.f:
            return ""
        try:
            return self.f.decrypt(token.encode()).decode()
        except InvalidToken:
            return ""


def clean_totp(raw: str) -> str:
    """Accept a plain key (with spaces) or an otpauth:// link from the QR code. Returns '' if invalid."""
    raw = (raw or "").strip()
    if raw.lower().startswith("otpauth://"):
        q = parse_qs(urlparse(raw).query)
        raw = unquote((q.get("secret") or [""])[0])
    key = raw.replace(" ", "").replace("-", "").upper()
    if len(key) < 16:
        return ""
    try:
        pyotp.TOTP(key).now()
    except Exception:
        return ""
    return key


def live_code(key: str, now: float | None = None):
    """Current 6 digit code and seconds until it changes."""
    now = time.time() if now is None else now
    return pyotp.TOTP(key).at(now), 30 - int(now) % 30
