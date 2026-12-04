"""Game folders. An account can be in several folders, because one PSN account often holds several games."""
import re
from collections import defaultdict

from sqlalchemy import func

from .db import AccountGame, Address, Game

COOLING = ("delivered", "cooling")


def clean_name(name: str) -> str:
    return re.sub(r"\s+", " ", (name or "").strip())[:80]


def get_or_create(s, name: str) -> Game | None:
    name = clean_name(name)
    if not name:
        return None
    g = s.query(Game).filter(Game.key == name.lower()).first()
    if not g:
        g = Game(name=name, key=name.lower())
        s.add(g)
        s.flush()
    return g


def all_games(s):
    return s.query(Game).order_by(func.lower(Game.name)).all()


def games_by_account(s, address_ids=None) -> dict:
    """{address_id: [game names]}"""
    q = s.query(AccountGame.address_id, Game.name).join(Game, Game.id == AccountGame.game_id)
    if address_ids is not None:
        if not address_ids:
            return {}
        q = q.filter(AccountGame.address_id.in_(list(address_ids)))
    out = defaultdict(list)
    for aid, name in q.order_by(func.lower(Game.name)).all():
        out[aid].append(name)
    return out


def set_games(s, address: Address, names) -> None:
    """Replace an account's games with this list of names (new names become new folders)."""
    wanted = {g.id for g in (get_or_create(s, n) for n in names) if g}
    have = {gid for (gid,) in s.query(AccountGame.game_id).filter(AccountGame.address_id == address.id)}
    for gid in have - wanted:
        s.query(AccountGame).filter_by(address_id=address.id, game_id=gid).delete()
    for gid in wanted - have:
        s.add(AccountGame(address_id=address.id, game_id=gid))


def add_to_game(s, game: Game, address_ids) -> int:
    have = {aid for (aid,) in s.query(AccountGame.address_id).filter(AccountGame.game_id == game.id)}
    new = [i for i in set(address_ids) if i not in have]
    s.add_all(AccountGame(address_id=i, game_id=game.id) for i in new)
    return len(new)


def remove_from_game(s, game: Game, address_ids) -> int:
    return (s.query(AccountGame).filter(AccountGame.game_id == game.id,
                                        AccountGame.address_id.in_(list(address_ids)))
            .delete(synchronize_session=False))


def rename(s, game: Game, new_name: str) -> Game:
    """Rename a folder. If another folder already has that name, the two are merged."""
    new_name = clean_name(new_name)
    if not new_name:
        return game
    other = s.query(Game).filter(Game.key == new_name.lower(), Game.id != game.id).first()
    if other:
        ids = [aid for (aid,) in s.query(AccountGame.address_id).filter(AccountGame.game_id == game.id)]
        add_to_game(s, other, ids)
        delete_game(s, game)
        return other
    game.name, game.key = new_name, new_name.lower()
    return game


def delete_game(s, game: Game) -> None:
    """Removes the folder only. The accounts in it are not touched."""
    s.query(AccountGame).filter(AccountGame.game_id == game.id).delete(synchronize_session=False)
    s.delete(game)


def forget_account(s, address_id: int) -> None:
    s.query(AccountGame).filter(AccountGame.address_id == address_id).delete(synchronize_session=False)


def having_all(s, game_ids):
    """Subquery of account ids that are in every one of these folders."""
    return (s.query(AccountGame.address_id)
            .filter(AccountGame.game_id.in_(list(game_ids)))
            .group_by(AccountGame.address_id)
            .having(func.count(func.distinct(AccountGame.game_id)) == len(set(game_ids)))
            .subquery())


def folder_stats(s) -> dict:
    """{game_id: {ready, setup, cooling, pending, total}}"""
    rows = (s.query(AccountGame.game_id, Address.status, Address.account_created_at.isnot(None), func.count())
            .join(Address, Address.id == AccountGame.address_id)
            .group_by(AccountGame.game_id, Address.status, Address.account_created_at.isnot(None)).all())
    out = defaultdict(lambda: {"ready": 0, "setup": 0, "cooling": 0, "pending": 0, "total": 0})
    for gid, status, is_set_up, n in rows:
        d = out[gid]
        d["total"] += n
        if status == "available":
            d["ready" if is_set_up else "setup"] += n
        elif status in COOLING:
            d["cooling"] += n
        elif status == "pending_deactivation":
            d["pending"] += n
    return out


def backfill_from_labels(s) -> int:
    """Turn the old one-label-per-account field into folders. Safe to run again."""
    linked = {aid for (aid,) in s.query(AccountGame.address_id).distinct()}
    made = 0
    for a in s.query(Address).filter(Address.label != "", Address.label.isnot(None)).all():
        if a.id in linked:
            continue
        g = get_or_create(s, a.label)
        if g:
            s.add(AccountGame(address_id=a.id, game_id=g.id))
            made += 1
    s.commit()
    return made


def bundles(s) -> list[dict]:
    """Group accounts by their exact set of games. Built from the tags, never stored."""
    by_acc = defaultdict(set)
    names = {g.id: g.name for g in s.query(Game)}
    for aid, gid in s.query(AccountGame.address_id, AccountGame.game_id):
        by_acc[aid].add(gid)
    rows = s.query(Address.id, Address.status, Address.account_created_at.isnot(None)).all()
    groups = {}
    for aid, status, is_set_up in rows:
        key = tuple(sorted(by_acc.get(aid, ()), key=lambda i: names[i].lower()))
        b = groups.setdefault(key, {"key": key, "names": [names[i] for i in key], "ids": [],
                                    "ready": 0, "setup": 0, "cooling": 0, "pending": 0})
        b["ids"].append(aid)
        if status == "available":
            b["ready" if is_set_up else "setup"] += 1
        elif status in COOLING:
            b["cooling"] += 1
        elif status == "pending_deactivation":
            b["pending"] += 1
    out = list(groups.values())
    for b in out:
        b["title"] = " + ".join(b["names"]) if b["names"] else "No games yet"
    # bundles with stock to sell first, then by size; the untagged group last
    out.sort(key=lambda b: (not b["names"], -b["ready"], -len(b["ids"]), b["title"].lower()))
    return out


def bundle_label(key_names) -> str:
    return " + ".join(key_names) if key_names else "No games yet"
