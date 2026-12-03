"""Account lifecycle: available -> delivered -> (6 months) -> pending_deactivation -> available."""
import calendar
from datetime import datetime, timedelta, timezone

from .db import Address, utcnow

COOLING = ("delivered", "cooling")


def add_months(dt: datetime, months: int) -> datetime:
    """Calendar months, clamping the day (31 Aug + 6 months -> 28/29 Feb)."""
    m = dt.month - 1 + months
    year, month = dt.year + m // 12, m % 12 + 1
    day = min(dt.day, calendar.monthrange(year, month)[1])
    return dt.replace(year=year, month=month, day=day)


def aware(dt):
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def set_status(addr: Address, status: str, months: int = 6, now: datetime | None = None,
               delivered_on: datetime | None = None):
    """Change status and keep the timer fields consistent."""
    now = now or utcnow()
    if status == addr.status and not (status == "delivered" and delivered_on):
        return
    if status in COOLING:
        start = delivered_on or (aware(addr.delivered_at) if addr.status in COOLING and addr.delivered_at else now)
        addr.delivered_at = start
        addr.cool_until = add_months(start, months)
    elif status == "available":
        addr.delivered_at = None
        addr.cool_until = None
    # pending_deactivation keeps its dates so you can see when it was used
    addr.status = status
    addr.status_changed_at = now


def advance(session, now: datetime | None = None) -> int:
    """Move every address whose cooldown has ended to pending_deactivation."""
    now = now or utcnow()
    due = (session.query(Address)
           .filter(Address.status.in_(COOLING), Address.cool_until.isnot(None))
           .all())
    moved = 0
    for a in due:
        if aware(a.cool_until) <= now:
            a.status = "pending_deactivation"
            a.status_changed_at = now
            moved += 1
    if moved:
        session.commit()
    return moved


def backfill(session, months: int = 6) -> int:
    """Give a timer to addresses marked delivered before the timer existed."""
    rows = (session.query(Address)
            .filter(Address.status.in_(COOLING), Address.cool_until.is_(None)).all())
    for a in rows:
        start = aware(a.status_changed_at) or utcnow()
        a.delivered_at = start
        a.cool_until = add_months(start, months)
    if rows:
        session.commit()
    return len(rows)


def days_left(addr: Address, now: datetime | None = None):
    if not addr.cool_until:
        return None
    now = now or utcnow()
    return (aware(addr.cool_until) - now).days


def progress(addr: Address, now: datetime | None = None) -> float:
    if not (addr.delivered_at and addr.cool_until):
        return 0.0
    now = now or utcnow()
    start, end = aware(addr.delivered_at), aware(addr.cool_until)
    total = (end - start).total_seconds() or 1
    return max(0.0, min(1.0, (now - start).total_seconds() / total))
