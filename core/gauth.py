"""Read Google Authenticator export QR codes (otpauth-migration://) and plain otpauth:// QR codes."""
import base64
import io
import re
from urllib.parse import parse_qs, unquote, urlparse

import numpy as np
from PIL import Image, ImageFilter, ImageOps

EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
ALGOS = {0: "SHA1", 1: "SHA1", 2: "SHA256", 3: "SHA512", 4: "MD5"}
DIGITS = {0: 6, 1: 6, 2: 8}


# ---- tiny protobuf reader (the export format is a small, fixed protobuf message) ----

def _varint(buf, i):
    shift = result = 0
    while True:
        b = buf[i]
        i += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, i
        shift += 7


def _fields(buf):
    i = 0
    while i < len(buf):
        key, i = _varint(buf, i)
        num, wire = key >> 3, key & 7
        if wire == 0:
            val, i = _varint(buf, i)
        elif wire == 2:
            ln, i = _varint(buf, i)
            val, i = buf[i:i + ln], i + ln
        elif wire == 1:
            val, i = buf[i:i + 8], i + 8
        elif wire == 5:
            val, i = buf[i:i + 4], i + 4
        else:
            raise ValueError("unsupported field type")
        yield num, val


def _entry(name, issuer, secret_b32, algo="SHA1", digits=6, kind="totp"):
    found = EMAIL.search(name or "")
    return {"name": name or "", "issuer": issuer or "", "email": found.group(0).lower() if found else "",
            "secret": secret_b32, "algorithm": algo, "digits": digits, "type": kind,
            "usable": kind == "totp" and algo == "SHA1" and digits == 6}


def parse_migration(uri: str) -> dict:
    """otpauth-migration://offline?data=... -> {entries, batch_index, batch_size}"""
    data = parse_qs(urlparse(uri).query).get("data", [""])[0]
    raw = base64.b64decode(unquote(data) + "==")
    out = {"entries": [], "batch_index": 0, "batch_size": 1}
    for num, val in _fields(raw):
        if num == 1:
            p = dict(secret=b"", name="", issuer="", algo=0, digits=0, type=0)
            for n, v in _fields(val):
                if n == 1:
                    p["secret"] = v
                elif n == 2:
                    p["name"] = v.decode("utf-8", "replace")
                elif n == 3:
                    p["issuer"] = v.decode("utf-8", "replace")
                elif n == 4:
                    p["algo"] = v
                elif n == 5:
                    p["digits"] = v
                elif n == 6:
                    p["type"] = v
            secret = base64.b32encode(p["secret"]).decode().rstrip("=")
            out["entries"].append(_entry(p["name"], p["issuer"], secret, ALGOS.get(p["algo"], "?"),
                                         DIGITS.get(p["digits"], 0), "hotp" if p["type"] == 1 else "totp"))
        elif num == 3:
            out["batch_size"] = val
        elif num == 4:
            out["batch_index"] = val
    return out


def parse_otpauth(uri: str) -> dict:
    u = urlparse(uri)
    q = parse_qs(u.query)
    label = unquote(u.path.lstrip("/"))
    secret = (q.get("secret", [""])[0] or "").replace(" ", "").upper().rstrip("=")
    return _entry(label, q.get("issuer", [""])[0], secret, (q.get("algorithm", ["SHA1"])[0] or "SHA1").upper(),
                  int(q.get("digits", ["6"])[0] or 6), u.netloc.lower() or "totp")


def _zxing(img) -> list[str]:
    try:
        import zxingcpp
    except ImportError:
        return []
    try:
        return [r.text for r in zxingcpp.read_barcodes(img, formats=zxingcpp.BarcodeFormat.QRCode) if r.text]
    except Exception:
        return []


def _opencv(img) -> list[str]:
    try:
        import cv2
    except ImportError:
        return []
    arr = np.array(img)
    det = cv2.QRCodeDetector()
    for attempt in (arr, cv2.resize(arr, None, fx=2, fy=2)):
        try:
            ok, decoded, _, _ = det.detectAndDecodeMulti(attempt)
            found = [t for t in (decoded if ok else []) if t]
            if not found:
                t, _, _ = det.detectAndDecode(attempt)
                found = [t] if t else []
        except Exception:
            found = []
        if found:
            return found
    return []


def decode_qr_texts(image_bytes: bytes) -> list[str]:
    """Every QR code text found in an image.

    Google Authenticator export codes are dense, and WhatsApp shrinks and compresses pictures, so this tries the
    stronger zxing reader first, then cleaned up and enlarged copies, and OpenCV last."""
    img = ImageOps.exif_transpose(Image.open(io.BytesIO(image_bytes))).convert("L")
    w, h = img.size
    big = img.resize((w * 2, h * 2), Image.LANCZOS)
    sharp = ImageOps.autocontrast(big).filter(ImageFilter.SHARPEN)
    tries = [img, sharp, big, img.point(lambda v: 255 if v > 128 else 0)]
    for attempt in tries:
        texts = _zxing(attempt)
        if texts:
            return list(dict.fromkeys(texts))
    for attempt in (img, sharp):
        texts = _opencv(attempt)
        if texts:
            return list(dict.fromkeys(texts))
    return []


def read_image(image_bytes: bytes) -> dict:
    """{entries, batches: [(index, size)], qr_found}"""
    entries, batches = [], []
    texts = decode_qr_texts(image_bytes)
    for t in texts:
        if t.startswith("otpauth-migration://"):
            m = parse_migration(t)
            entries += m["entries"]
            batches.append((m["batch_index"], m["batch_size"]))
        elif t.startswith("otpauth://"):
            entries.append(parse_otpauth(t))
    return {"entries": entries, "batches": batches, "qr_found": bool(texts)}
