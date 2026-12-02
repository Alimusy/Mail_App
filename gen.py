import re
import secrets

from sqlalchemy.exc import IntegrityError

from .db import Address

# No 0, o, 1, l or i, so addresses are easy to read out and type.
ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"


def clean_prefix(prefix: str) -> str:
    return re.sub(r"[^a-z0-9]", "", prefix.lower())[:20]


def clean_domain(domain: str) -> str:
    return domain.strip().lower().lstrip("@")


def make_local_part(prefix: str, length: int) -> str:
    rand = "".join(secrets.choice(ALPHABET) for _ in range(length))
    return clean_prefix(prefix) + rand


def generate(session, count: int, domain: str, prefix: str = "", label: str = "",
             length: int = 8, max_count: int = 2000):
    """Create unique addresses, save them, and return the list of emails."""
    count = max(1, min(int(count), max_count))
    domain = clean_domain(domain)
    made, attempts = [], 0
    while len(made) < count and attempts < count * 5:
        attempts += 1
        email = f"{make_local_part(prefix, length)}@{domain}"
        session.add(Address(email=email, label=label.strip()[:80]))
        try:
            session.commit()
            made.append(email)
        except IntegrityError:
            session.rollback()
    return made
