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
