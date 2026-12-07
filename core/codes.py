"""Backup codes: each works once, so hand out the next unused one and remember it was used."""
from .db import BackupCode, utcnow

LOW = 3


def set_codes(s, vault, address, codes) -> int:
    """Replace an account's unused codes with this list (used ones are kept as history)."""
    s.query(BackupCode).filter(BackupCode.address_id == address.id, BackupCode.used_at.is_(None)).delete()
    seen = set()
    n = 0
    for i, c in enumerate(codes):
        c = (c or "").strip()
        if not c or c in seen:
            continue
        seen.add(c)
        s.add(BackupCode(address_id=address.id, position=i, code_enc=vault.lock(c)))
        n += 1
    return n


def counts(s, address_ids) -> dict:
    """{address_id: (unused, total)}"""
    from sqlalchemy import case, func
    if not address_ids:
        return {}
    rows = (s.query(BackupCode.address_id, func.count(BackupCode.id),
                    func.sum(case((BackupCode.used_at.is_(None), 1), else_=0)))
            .filter(BackupCode.address_id.in_(list(address_ids))).group_by(BackupCode.address_id).all())
    return {aid: (int(unused or 0), int(total)) for aid, total, unused in rows}


def next_code(s, vault, address_id):
    """(BackupCode, plain code) for the next unused code, or (None, '')."""
    bc = (s.query(BackupCode).filter(BackupCode.address_id == address_id, BackupCode.used_at.is_(None))
          .order_by(BackupCode.position, BackupCode.id).first())
    return (bc, vault.unlock(bc.code_enc)) if bc else (None, "")


def mark_used(s, bc, note: str = ""):
    bc.used_at = utcnow()
    bc.note = (note or "")[:200]


def all_codes(s, vault, address_id) -> list[dict]:
    rows = (s.query(BackupCode).filter(BackupCode.address_id == address_id)
            .order_by(BackupCode.position, BackupCode.id).all())
    return [{"code": vault.unlock(r.code_enc), "used_at": r.used_at, "note": r.note} for r in rows]


def forget_account(s, address_id):
    s.query(BackupCode).filter(BackupCode.address_id == address_id).delete(synchronize_session=False)
