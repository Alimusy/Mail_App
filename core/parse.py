import re
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from email.utils import getaddresses, parsedate_to_datetime

HINTED = re.compile(r"(?:code|verification|verify|security)\D{0,40}(\d{6})(?!\d)", re.I)
PLAIN6 = re.compile(r"(?<!\d)(\d{6})(?!\d)")
FOR_RE = re.compile(r"\bfor\s+<?([^\s<>;]+@[^\s<>;]+)>?", re.I)

# Where the original recipient is most likely to appear on a catch all mailbox.
RECIPIENT_HEADERS = ["X-Original-To", "X-Envelope-To", "Envelope-To", "To", "Cc", "Delivered-To"]


def strip_html(html: str) -> str:
    html = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
    html = re.sub(r"(?s)<[^>]+>", " ", html)
    return re.sub(r"\s+", " ", html).strip()


def find_code(*parts: str) -> str:
    joined = " ".join(p for p in parts if p)
    m = HINTED.search(joined) or PLAIN6.search(joined)
    return m.group(1) if m else ""


def find_recipient(msg, domain: str, mailbox: str) -> str:
    domain, mailbox = domain.lower(), mailbox.lower()

    def ok(addr):
        addr = addr.lower().strip()
        return addr.endswith("@" + domain) and addr != mailbox

    for name in RECIPIENT_HEADERS:
        values = [str(v) for v in (msg.get_all(name) or [])]
        for _, addr in getaddresses(values):
            if ok(addr):
                return addr.lower()
    for received in msg.get_all("Received") or []:
        m = FOR_RE.search(str(received))
        if m and ok(m.group(1)):
            return m.group(1).lower()
    return mailbox  # nothing matched: file it under the mailbox itself


def parse_message(raw: bytes, domain: str, mailbox: str) -> dict:
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    text_part = msg.get_body(preferencelist=("plain",))
    html_part = msg.get_body(preferencelist=("html",))
    text = text_part.get_content() if text_part else ""
    if not text and html_part:
        text = strip_html(html_part.get_content())
    subject = str(msg.get("subject", "") or "")
    try:
        when = parsedate_to_datetime(str(msg.get("date")))
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
    except Exception:
        when = datetime.now(timezone.utc)
    return {
        "message_id": str(msg.get("message-id", "") or "").strip(),
        "to": find_recipient(msg, domain, mailbox),
        "from": str(msg.get("from", "") or "")[:300],
        "subject": subject[:600],
        "text": text[:60000],
        "code": find_code(subject, text),
        "date": when,
    }
