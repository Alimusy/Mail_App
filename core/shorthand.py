"""Short game codes your brother uses, like gwmk11, split into games using a list you keep in the app."""
import json
import re

from .db import get_meta, set_meta

KEY = "game_shorthand"


def norm(t: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (t or "").lower())


def load(s) -> dict:
    try:
        data = json.loads(get_meta(s, KEY, "{}") or "{}")
    except ValueError:
        data = {}
    return {norm(k): v for k, v in data.items() if norm(k) and v}


def save(s, mapping: dict):
    clean = {norm(k): (v or "").strip() for k, v in mapping.items() if norm(k) and (v or "").strip()}
    set_meta(s, KEY, json.dumps(clean, sort_keys=True))
    s.commit()


def split(raw: str, mapping: dict, game_names=()) -> tuple[list[str], str]:
    """Turn 'gwmk11' or 'FC 26' into game names. Returns (games, part it could not read)."""
    from .known_games import JOINERS, KNOWN
    pieces = dict(mapping)
    same = {}  # an existing folder like "FC 26" wins over the app's own name for that game
    for g in game_names:
        if norm(g) in KNOWN and ";" not in KNOWN[norm(g)]:
            same[KNOWN[norm(g)]] = g
    for k, v in KNOWN.items():  # full names and misspellings the app already knows
        pieces.setdefault(k, ";".join(same.get(x, x) for x in v.split(";")))
    for k, v in JOINERS.items():
        pieces.setdefault(k, v)
    for g in game_names:  # full game names also count, so 'FC 26' works without a code
        pieces.setdefault(norm(g), g)
    text = norm(raw)
    if not text:
        return [], ""
    keys = sorted(pieces, key=len, reverse=True)
    # Shortest split into known pieces (dynamic programming), so 'allmk11' -> all + mk11.
    best = {0: []}
    for i in range(len(text)):
        if i not in best:
            continue
        for k in keys:
            if text.startswith(k, i):
                j = i + len(k)
                if j not in best or len(best[j]) > len(best[i]) + 1:
                    best[j] = best[i] + [k]
    if len(text) in best:
        games = []
        for k in best[len(text)]:
            for g in re.split(r"\s*[;,]\s*", pieces[k] or ""):  # one code can stand for several games
                if g and g not in games:
                    games.append(g)
        return games, ""
    reach = max(best)
    return [], text[reach:] if reach else text


def is_games(token: str, mapping: dict, game_names=()) -> bool:
    """True when the whole token reads as games, so it cannot be the password."""
    games, rest = split(token, mapping, game_names)
    return bool(games) and not rest
