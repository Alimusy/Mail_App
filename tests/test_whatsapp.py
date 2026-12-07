import io
import zipfile

from core.whatsapp import accounts_in, messages, pair, read_export, read_pasted

IOS = """[07/12/2026, 16:40:01] Bro: Good evening
[07/12/2026, 16:41:12] Bro: mdjteecgg5031@imalias.com FC 26 abuhameehkdat12
[07/12/2026, 16:41:20] Bro: ‎<attached: 00000012-PHOTO-2026-12-07-16-41-20.jpg>
[07/12/2026, 16:45:00] Bro: abc123@imalias.com gwmk11 Pass9word
[07/12/2026, 16:45:30] Bro: ‎<attached: 00000013-PHOTO-2026-12-07-16-45-30.jpg>
[07/12/2026, 16:50:00] Bro: zz@imalias.com allmkxl NoShot55
[07/12/2026, 16:52:00] Bro: thanks
"""
ANDROID = """07/12/2026, 16:41 - Bro: xy1@imalias.com
gtmkxl
Secret77
07/12/2026, 16:41 - Bro: IMG-20261207-WA0003.jpg (file attached)
07/12/2026, 16:42 - Me: ok
"""


def test_ios_export_pairs_screenshot_with_the_message_before_it():
    rows = pair(messages(IOS))
    assert [(r["email"], r["games_raw"], r["password"], r["image"]) for r in rows] == [
        ("mdjteecgg5031@imalias.com", "FC 26", "abuhameehkdat12", "00000012-PHOTO-2026-12-07-16-41-20.jpg"),
        ("abc123@imalias.com", "gwmk11", "Pass9word", "00000013-PHOTO-2026-12-07-16-45-30.jpg"),
        ("zz@imalias.com", "allmkxl", "NoShot55", None),
    ]


def test_android_export_with_multi_line_message():
    rows = pair(messages(ANDROID))
    assert [(r["email"], r["games_raw"], r["password"], r["image"]) for r in rows] == [
        ("xy1@imalias.com", "gtmkxl", "Secret77", "IMG-20261207-WA0003.jpg")]


def test_zip_export_brings_images():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("_chat.txt", IOS)
        z.writestr("00000012-PHOTO-2026-12-07-16-41-20.jpg", b"img1")
    rows, images = read_export(buf.getvalue())
    assert len(rows) == 3 and images == {"00000012-PHOTO-2026-12-07-16-41-20.jpg": b"img1"}


def test_two_accounts_in_one_message_and_pasted_fallback():
    assert [a["email"] for a in accounts_in("a@x.org gw p1\nb@x.org gt p2")] == ["a@x.org", "b@x.org"]
    rows, images = read_pasted("a@x.org gw p1\nb@x.org gt p2", [b"one"])
    assert rows[0]["image"] == "screenshot 1" and rows[1]["image"] is None and images == {"screenshot 1": b"one"}


def test_message_dates_are_kept():
    rows = pair(messages(IOS))
    assert rows[0]["sent_at"].strftime("%Y-%m-%d %H:%M") == "2026-12-07 16:41"
    rows = pair(messages("12/25/2026, 9:05 PM - Bro: q@x.org gw pw1\n"))  # a US style phone
    assert rows[0]["sent_at"].strftime("%Y-%m-%d %H:%M") == "2026-12-25 21:05"
    rows = pair(messages("[03/07/26, 08:15:00] Bro: r@x.org gw pw2\n"))
    assert rows[0]["sent_at"].strftime("%Y-%m-%d") == "2026-07-03"


LOOP = """[01/06/2026, 10:00:00] Bro: a1@imalias.com gw passA
[01/06/2026, 10:00:10] Bro: ‎<attached: 001-PHOTO.jpg>
[01/06/2026, 10:05:00] Bro: b2@imalias.com gt passB
[01/06/2026, 10:05:10] Bro: ‎<attached: 002-PHOTO.jpg>
[02/06/2026, 18:00:00] Me: a1@imalias.com gw passA
[02/06/2026, 18:00:05] Me: done
[05/12/2026, 09:00:00] Bro: a1@imalias.com gw passA
[05/12/2026, 09:00:10] Bro: ‎<attached: 003-PHOTO.jpg>
[06/12/2026, 09:00:00] Bro: c3@imalias.com mk11 passC
[06/12/2026, 20:00:00] Me: c3@imalias.com mk11 passC
"""


def test_sent_back_accounts_are_ready_and_latest_round_counts():
    from core.whatsapp import guess_me, merge
    rows = pair(messages(LOOP))
    assert guess_me(rows) == "Me"
    got = {r["email"]: r for r in merge(rows, "Me")}
    assert len(got) == 3
    assert got["a1@imalias.com"]["state"] == "Deactivate"  # sent again in December, not back yet
    assert got["a1@imalias.com"]["due_at"].strftime("%Y-%m-%d") == "2026-12-05"
    assert got["a1@imalias.com"]["image"] == "003-PHOTO.jpg"
    assert got["b2@imalias.com"]["state"] == "Deactivate"
    assert got["c3@imalias.com"]["state"] == "Ready"
    assert got["c3@imalias.com"]["returned_at"].strftime("%Y-%m-%d") == "2026-12-06"


def test_edited_marker_and_trailing_zero_are_not_the_password():
    from core.shorthand import is_games
    from core.whatsapp import settle_password
    a = accounts_in("q@imalias.com gtmkxl qwerty10 0 <This message was edited>")[0]
    assert (a["games_raw"], a["password"], a["note"]) == ("gtmkxl", "qwerty10", "0")
    a = accounts_in("q@imalias.com abuhameedat12 mortal kombat 11")[0]
    settle_password(a, lambda t: is_games(t, {}))
    assert a["password"] == "abuhameedat12"
    b = accounts_in("q@imalias.com abuhameedat12 gtmkxl")[0]
    settle_password(b, lambda t: is_games(t, {"gt": "Ghost of Tsushima"}))
    assert (b["password"], b["games_raw"]) == ("abuhameedat12", "gtmkxl")


BULK = "".join(f"[07/12/2026, 18:00:{i:02d}] Bro: acc{i}@imalias.com gtmkxl pass{i}word\n" for i in range(20)) + \
       "".join(f"[07/12/2026, 18:01:{i:02d}] Bro: ‎<attached: {i:03d}-PHOTO.jpg>\n" for i in range(20)) + \
       "[07/12/2026, 18:05:00] Me: ok\n"


def test_bulk_send_pairs_screenshots_in_order():
    rows = pair(messages(BULK))
    assert len(rows) == 20
    assert all(r["image"] == f"{i:03d}-PHOTO.jpg" for i, r in enumerate(rows))
    assert not any(r["pair_unsure"] for r in rows)


def test_bulk_send_with_a_missing_screenshot_is_flagged():
    chat = BULK.replace("[07/12/2026, 18:01:19] Bro: ‎<attached: 019-PHOTO.jpg>\n", "")
    rows = pair(messages(chat))
    assert rows[18]["image"] == "018-PHOTO.jpg" and rows[19]["image"] is None
    assert all(r["pair_unsure"] for r in rows)


def test_next_batch_does_not_steal_screenshots():
    chat = ("[01/12/2026, 10:00:00] Bro: a@x.org gw passA1\n[01/12/2026, 10:00:05] Bro: b@x.org gw passB1\n"
            "[01/12/2026, 10:01:00] Bro: ‎<attached: 1.jpg>\n"
            "[02/12/2026, 10:00:00] Bro: c@x.org gw passC1\n[02/12/2026, 10:01:00] Bro: ‎<attached: 2.jpg>\n")
    rows = {r["email"]: r for r in pair(messages(chat))}
    assert rows["a@x.org"]["image"] == "1.jpg" and rows["b@x.org"]["image"] is None
    assert rows["c@x.org"]["image"] == "2.jpg" and not rows["c@x.org"]["pair_unsure"]
