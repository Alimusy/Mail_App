"""Read PSN backup codes from a screenshot (RapidOCR, runs on the server, no outside service)."""
import io
import re

import numpy as np
from PIL import Image, ImageOps

CODE_RE = re.compile(r"^[A-Za-z0-9]{6}$")
# Six letter words that appear on Sony's page and are not codes.
NOT_CODES = {"backup", "future", "change", "verify", "always", "please", "screen", "secure", "should"}
WHITELIST = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
_engine = None


def _second_opinion(img, box):
    """Tesseract reading of the same spot, or None if Tesseract is not installed."""
    try:
        import pytesseract
        xs, ys = [p[0] for p in box], [p[1] for p in box]
        pad = 10
        crop = img.convert("L").crop((max(min(xs) - pad, 0), max(min(ys) - pad, 0), max(xs) + pad, max(ys) + pad))
        crop = crop.resize((crop.width * 3, crop.height * 3), Image.LANCZOS)
        t = pytesseract.image_to_string(crop, config=f"--psm 7 -c tessedit_char_whitelist={WHITELIST}")
        return re.sub(r"[^A-Za-z0-9]", "", t)
    except Exception:
        return None


def _get_engine():
    global _engine
    if _engine is None:
        from rapidocr_onnxruntime import RapidOCR
        _engine = RapidOCR()
    return _engine


def available() -> bool:
    try:
        _get_engine()
        return True
    except Exception:
        return False


def read_backup_codes(data: bytes) -> list[dict]:
    """[{code, sure}] in reading order. sure=False: the reader was not confident, check that one."""
    img = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
    result, _ = _get_engine()(np.array(img))
    lines = [(box, (text or "").strip(), float(score)) for box, text, score in (result or [])]  # score arrives as text
    if not lines:
        return []
    top_y = lambda box: min(p[1] for p in box)
    # Codes sit between "...used only once." and "It's recommended..." when those lines are visible.
    upper = [top_y(b) for b, t, _ in lines if re.search(r"\bonce\b", t, re.I)]
    lower = [top_y(b) for b, t, _ in lines if re.search(r"recommended", t, re.I)]
    y_min = max(upper) if upper else -1
    y_max = min(lower) if lower else 10 ** 9
    found = []
    for box, text, score in lines:
        y = top_y(box)
        if not (y_min < y < y_max):
            continue
        parts = [p for p in text.split() if CODE_RE.match(p) and p.lower() not in NOT_CODES]
        for i, part in enumerate(parts):
            other = _second_opinion(img, box) if len(parts) == 1 else None
            # Sure only when a second reader agrees; without one, a low score means check it.
            sure = (other == part) if other is not None else score >= 0.6
            found.append({"code": part, "sure": sure, "other": other, "x": min(p[0] for p in box) + i, "y": y})
    if not found:
        return []
    found.sort(key=lambda f: (round(f["y"] / 20), f["x"]))
    return [{"code": f["code"], "sure": f["sure"], "other": f["other"]} for f in found]


def parse_typed_codes(text: str) -> list[str]:
    """Codes typed or pasted by hand: any 6 letter or number groups."""
    return [t for t in re.findall(r"[A-Za-z0-9]+", text or "") if CODE_RE.match(t) and t.lower() not in NOT_CODES]
