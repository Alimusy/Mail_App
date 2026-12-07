import base64
import io
from urllib.parse import quote

import numpy as np
import pyotp
import pytest

from core.accounts import live_code
from core.gauth import parse_migration, parse_otpauth, read_image


def _varint(n):
    out = b""
    while True:
        b = n & 0x7F
        n >>= 7
        out += bytes([b | (0x80 if n else 0)])
        if not n:
            return out


def _ld(field, data):
    return _varint((field << 3) | 2) + _varint(len(data)) + data


def _vi(field, n):
    return _varint(field << 3) + _varint(n)


def migration_uri(accounts, index=0, size=1):
    payload = b""
    for name, secret in accounts:
        p = _ld(1, base64.b32decode(secret)) + _ld(2, name.encode()) + _ld(3, b"PlayStation") + _vi(4, 1) + _vi(5, 1) + _vi(6, 2)
        payload += _ld(1, p)
    payload += _vi(2, 1) + _vi(3, size) + _vi(4, index) + _vi(5, 12345)
    return "otpauth-migration://offline?data=" + quote(base64.b64encode(payload).decode())


S1, S2 = pyotp.random_base32(), pyotp.random_base32()


def test_parse_export_payload():
    m = parse_migration(migration_uri([("PlayStation:demo1@imalias.com", S1), ("demo2@imalias.com", S2)], 1, 3))
    assert m["batch_index"] == 1 and m["batch_size"] == 3
    a, b = m["entries"]
    assert (a["email"], a["secret"], a["usable"]) == ("demo1@imalias.com", S1, True)
    assert b["email"] == "demo2@imalias.com" and live_code(b["secret"], now=1700000000)[0] == pyotp.TOTP(S2).at(1700000000)


def test_parse_plain_otpauth():
    e = parse_otpauth(f"otpauth://totp/PlayStation:x%40y.com?secret={S1}&issuer=PlayStation")
    assert e["email"] == "x@y.com" and e["secret"] == S1 and e["usable"]


def _qr_png(text):
    cv2 = pytest.importorskip("cv2")
    enc = cv2.QRCodeEncoder.create()
    img = enc.encode(text)
    img = cv2.resize(img, None, fx=8, fy=8, interpolation=cv2.INTER_NEAREST)
    img = cv2.copyMakeBorder(img, 80, 80, 80, 80, cv2.BORDER_CONSTANT, value=255)
    ok, buf = cv2.imencode(".png", img)
    return buf.tobytes()


def test_reads_export_qr_from_an_image():
    png = _qr_png(migration_uri([("PlayStation:demo1@imalias.com", S1)]))
    r = read_image(png)
    assert r["qr_found"] and r["batches"] == [(0, 1)]
    assert [(e["email"], e["secret"]) for e in r["entries"]] == [("demo1@imalias.com", S1)]


def test_image_without_qr():
    from PIL import Image
    buf = io.BytesIO(); Image.new("RGB", (300, 300), "white").save(buf, "PNG")
    assert read_image(buf.getvalue()) == {"entries": [], "batches": [], "qr_found": False}
