"""Sign in lockout: too many wrong passwords from one place locks it for a while."""
import json
import time

from .db import get_meta, set_meta

MAX_TRIES = 5        # per place
MAX_TOTAL = 30       # from everywhere together, in case an attacker fakes their address
WINDOW = 15 * 60     # seconds
EVERYONE = "*all*"


def _key(who: str) -> str:
    return f"login_fails:{who or 'unknown'}"


def _recent(session, who, now):
    try:
        times = json.loads(get_meta(session, _key(who), "[]") or "[]")
    except ValueError:
        times = []
    return [t for t in times if now - t < WINDOW]


def _wait(recent, limit, now):
    return 0 if len(recent) < limit else int(sorted(recent)[-limit] + WINDOW - now) + 1


def locked_for(session, who: str, now: float | None = None) -> int:
    """Seconds left on the lock, or 0 if sign in is allowed."""
    now = time.time() if now is None else now
    return max(_wait(_recent(session, who, now), MAX_TRIES, now),
               _wait(_recent(session, EVERYONE, now), MAX_TOTAL, now))


def record_failure(session, who: str, now: float | None = None) -> int:
    """Store a failed try. Returns tries left before the lock."""
    now = time.time() if now is None else now
    recent = _recent(session, who, now) + [now]
    total = _recent(session, EVERYONE, now) + [now]
    set_meta(session, _key(who), json.dumps(recent[-MAX_TRIES:]))
    set_meta(session, _key(EVERYONE), json.dumps(total[-MAX_TOTAL:]))
    session.commit()
    if len(total) >= MAX_TOTAL:
        return 0
    return max(MAX_TRIES - len(recent), 0)


def clear(session, who: str):
    set_meta(session, _key(who), "[]")
    session.commit()
