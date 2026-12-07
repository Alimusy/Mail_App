"""Sales records and the search used by quick find."""
import re
from datetime import datetime, timedelta

from sqlalchemy import func, or_

from .db import Address, Sale, utcnow


def clean_phone(phone: str) -> str:
    return re.sub(r"[^\d+]", "", phone or "")[:40]


def parse_price(raw) -> int:
    digits = re.sub(r"[^\d]", "", str(raw or ""))
    return int(digits) if digits else 0


def record_sale(s, address: Address, games: list[str], customer="", phone="", price=0, note="", when=None) -> Sale:
    sale = Sale(address_id=address.id, email=address.email, games=", ".join(games)[:400],
                customer=(customer or "").strip()[:120], phone=clean_phone(phone),
                price=max(int(price or 0), 0), note=(note or "")[:2000], sold_at=when or utcnow())
    s.add(sale)
    return sale


def totals(s, since: datetime) -> tuple[int, int]:
    """(number of sales, naira) since a moment."""
    from datetime import timezone
    since = since.astimezone(timezone.utc) if since.tzinfo else since
    n, total = s.query(func.count(Sale.id), func.coalesce(func.sum(Sale.price), 0)).filter(Sale.sold_at >= since).one()
    return int(n), int(total)


def last_sale_for(s, address_ids) -> dict:
    """{address_id: newest Sale}"""
    out = {}
    if not address_ids:
        return out
    for sale in (s.query(Sale).filter(Sale.address_id.in_(list(address_ids)))
                 .order_by(Sale.sold_at.desc()).all()):
        out.setdefault(sale.address_id, sale)
    return out


def find_accounts(s, text: str, limit: int = 8):
    """Accounts whose email or Online ID matches, plus accounts sold to a matching customer or phone."""
    q = (text or "").strip().lower()
    if len(q) < 2:
        return []
    like = f"%{q}%"
    direct = (s.query(Address).filter(or_(Address.email.like(like), func.lower(Address.psn_id).like(like)))
              .order_by(Address.id.desc()).limit(limit).all())
    phone = clean_phone(q)
    conds = [func.lower(Sale.customer).like(like)]
    if len(phone) >= 4:
        conds.append(Sale.phone.like(f"%{phone}%"))
    sold_ids = [i for (i,) in s.query(Sale.address_id).filter(or_(*conds), Sale.address_id.isnot(None))
                .order_by(Sale.sold_at.desc()).limit(limit * 3)]
    seen = {a.id for a in direct}
    extra = [a for a in (s.get(Address, i) for i in dict.fromkeys(sold_ids)) if a and a.id not in seen]
    return (direct + extra)[:limit]


def week_start(now_local: datetime) -> datetime:
    d = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    return d - timedelta(days=d.weekday())
