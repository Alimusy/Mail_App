"""Read a WhatsApp chat export: account messages (email, games, password) and the screenshot after each."""
import io
import re
import zipfile
from datetime import datetime
from zoneinfo import ZoneInfo

LAGOS = ZoneInfo("Africa/Lagos")

EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp", ".heic")
# iPhone:  [07/12/2026, 16:47:12] Name: text
# Android: 07/12/2026, 16:47 - Name: text
HEADER = re.compile(r"^‎?\[?(\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}),? (\d{1,2}:\d{2}(?::\d{2})?(?:\s?[APap][Mm])?)\]?(?: -)? ([^:]{1,60}): (.*)$")
ATTACH_IOS = re.compile(r"<attached: ([^>]+)>")
ATTACH_ANDROID = re.compile(r"([\w\-. ]+\.(?:jpe?g|png|webp|heic)) \((?:file attached|fichier joint|archivo adjunto)\)", re.I)
INVISIBLE = "‎‏‪‬﻿"


def _when(date_s: str, time_s: str):
    """WhatsApp writes dates the way the phone is set. Nigerian phones use day/month/year."""
    parts = re.split(r"[/.\-]", date_s)
    try:
        d, m, y = (int(x) for x in parts)
        if m > 12 and d <= 12:  # a US style phone: month/day/year
            d, m = m, d
        if y < 100:
            y += 2000
        t = time_s.strip().upper()
        pm, am = t.endswith("PM"), t.endswith("AM")
        hh, mm = (int(x) for x in re.sub(r"[^\d:]", "", t).split(":")[:2])
        if pm and hh < 12:
            hh += 12
        if am and hh == 12:
            hh = 0
        return datetime(y, m, d, hh, mm, tzinfo=LAGOS)
    except (ValueError, TypeError):
        return None


def _clean(t: str) -> str:
    return t.translate({ord(c): None for c in INVISIBLE}).strip()


def messages(chat_text: str) -> list[dict]:
    """[{sender, text, attachment}] in order. Lines without a header belong to the message above."""
    out = []
    for raw in chat_text.splitlines():
        line = _clean(raw)
        m = HEADER.match(line)
        if m:
            text = m.group(4)
            att = ATTACH_IOS.search(text) or ATTACH_ANDROID.search(text)
            out.append({"sender": m.group(3).strip(), "text": "" if att else text,
                        "attachment": att.group(1).strip() if att else None,
                        "sent_at": _when(m.group(1), m.group(2))})
        elif out and line:
            out[-1]["text"] = (out[-1]["text"] + "\n" + line).strip()
    return out


# Text WhatsApp adds to a message in the export, which is not part of what was typed.
WA_NOTES = re.compile(r"<?\s*(?:this message was (?:edited|deleted)|you deleted this message|image omitted|"
                      r"media omitted|sticker omitted)\s*>?", re.I)
COUNT_WORD = re.compile(r"^(?:0|zero)$", re.I)


def accounts_in(text: str) -> list[dict]:
    """Split one message into accounts: email, games and password.

    The password is usually the last word. A 0 or zero at the very end is kept as a
    note, not taken as the password. Words are kept so the password can be moved to the front later, when the
    last word turns out to be a game."""
    found = []
    text = WA_NOTES.sub(" ", text or "")
    spans = [m for m in EMAIL.finditer(text)]
    for i, m in enumerate(spans):
        end = spans[i + 1].start() if i + 1 < len(spans) else len(text)
        words = text[m.end():end].split()
        note = ""
        if len(words) > 1 and COUNT_WORD.match(words[-1]):
            note = words.pop()
        password = words[-1] if words else ""
        games = " ".join(words[:-1]) if len(words) > 1 else ""
        found.append({"email": m.group(0).lower(), "games_raw": games, "password": password, "note": note,
                      "words": words})
    return found


def settle_password(row: dict, is_games) -> dict:
    """The password is the last word, unless only taking the first word leaves the rest reading as games."""
    words = row.get("words") or []
    if len(words) > 1 and not is_games(" ".join(words[:-1])) and is_games(" ".join(words[1:])):
        row["password"], row["games_raw"] = words[0], " ".join(words[1:])
    return row


def pair(msgs: list[dict]) -> list[dict]:
    """Give each account its screenshot.

    When many accounts are sent at once, WhatsApp delivers all the text messages first and then all the
    screenshots, in the same order. So screenshots fill the accounts waiting from that sender, first come first
    served. A batch closes when that sender starts typing accounts again after screenshots arrived. If a batch
    has a different number of screenshots and accounts, every row in it is flagged so the order can be checked."""
    rows = []
    queue = {}  # sender -> {"waiting": [...], "rows": [...], "images": int}

    def close(sender):
        b = queue.pop(sender, None)
        if b and len(b["rows"]) > 1 and b["images"] != len(b["rows"]):
            for r in b["rows"]:
                r["pair_unsure"] = f'{len(b["rows"])} accounts but {b["images"]} screenshots sent together'

    for msg in msgs:
        who = msg.get("sender", "")
        if msg["attachment"] and msg["attachment"].lower().endswith(IMAGE_EXT):
            b = queue.get(who)
            if b:
                b["images"] += 1
                if b["waiting"]:
                    b["waiting"].pop(0)["image"] = msg["attachment"]
            continue
        accs = accounts_in(msg["text"])
        if not accs:
            continue
        b = queue.get(who)
        if b and b["images"]:
            close(who)
            b = None
        if not b:
            b = queue[who] = {"waiting": [], "rows": [], "images": 0}
        for a in accs:
            a.update(image=None, sent_at=msg.get("sent_at"), sender=who, pair_unsure="")
            rows.append(a)
            b["waiting"].append(a)
            b["rows"].append(a)
    for who in list(queue):
        close(who)
    return rows


def senders(rows: list[dict]) -> list[str]:
    """Names that sent account messages, the one who sent the most screenshots first."""
    shots, seen = {}, []
    for r in rows:
        if r.get("sender") not in seen:
            seen.append(r.get("sender"))
        shots[r.get("sender")] = shots.get(r.get("sender"), 0) + (1 if r.get("image") else 0)
    return sorted(seen, key=lambda n: -shots[n])


def guess_me(rows: list[dict]):
    """The person who sends accounts back usually sends fewer screenshots than the one who sends them in."""
    names = senders(rows)
    return names[-1] if len(names) > 1 else None


def merge(rows: list[dict], me=None) -> list[dict]:
    """One row per email, following the chat in order.

    Your brother sends an account when it is due for deactivation. You deactivate it and send it back in the same
    chat. So an account whose last message is from you is done (Ready), and one whose last message is from him is
    still waiting (Deactivate), due on the day he sent it. Accounts can go round this loop many times."""
    out = {}
    for r in rows:
        cur = out.get(r["email"])
        if me and r.get("sender") == me:
            if cur:
                cur["returned_at"] = r.get("sent_at")
            else:
                out[r["email"]] = {**r, "due_at": None, "returned_at": r.get("sent_at")}
            continue
        new = {**r, "due_at": r.get("sent_at"), "returned_at": None}
        if cur:
            for k in ("image", "password", "games_raw"):
                if not new.get(k) and cur.get(k):
                    new[k] = cur[k]
        out[r["email"]] = new
    for r in out.values():
        r["state"] = "Ready" if r["returned_at"] else "Deactivate"
    return list(out.values())


def read_export(data: bytes) -> tuple[list[dict], dict]:
    """From an exported chat zip (or a plain .txt): (accounts, {image name: bytes})."""
    images, chat = {}, ""
    if data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for name in z.namelist():
                base = name.rsplit("/", 1)[-1]
                if base.lower().endswith(".txt") and not chat:
                    chat = z.read(name).decode("utf-8", "replace")
                elif base.lower().endswith(IMAGE_EXT):
                    if z.getinfo(name).file_size < 15 * 1024 * 1024:
                        images[base] = z.read(name)
    else:
        chat = data.decode("utf-8", "replace")
    return pair(messages(chat)), images


def read_pasted(text: str, screenshots: list[bytes]) -> tuple[list[dict], dict]:
    """Fallback without an export: pasted messages plus screenshots in the same order."""
    rows = accounts_in(text or "")
    images = {}
    for row in rows:
        row["sent_at"] = None
        row["sender"] = ""
    for i, (row, img) in enumerate(zip(rows, screenshots)):
        name = f"screenshot {i + 1}"
        row["image"] = name
        images[name] = img
    for row in rows[len(screenshots):]:
        row["image"] = None
    return rows, images
