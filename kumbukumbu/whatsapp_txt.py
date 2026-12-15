"""Parse WhatsApp's own "Export chat" text file, so the MVP works for anyone
with no connector. Handles Android ("12/12/2026, 07:00 - Name: text") and
iPhone ("[12/12/26, 07:00:00] Name: text") layouts, multi-line messages and
media placeholders. Dates are read day-first unless told otherwise.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import re

LINE_A = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{2,4}),?\s+(\d{1,2}):(\d{2})(?::\d{2})?\s*([APap][Mm])?\s+-\s+([^:]+?):\s?(.*)$")
LINE_B = re.compile(r"^\[(\d{1,2})/(\d{1,2})/(\d{2,4}),?\s+(\d{1,2}):(\d{2})(?::\d{2})?\s*([APap][Mm])?\]\s+([^:]+?):\s?(.*)$")
MEDIA = [
    (re.compile(r"^<?(image|photo) omitted>?$|^IMG-\S+ \(file attached\)$", re.I), "image"),
    (re.compile(r"^<?video omitted>?$|^VID-\S+ \(file attached\)$", re.I), "video"),
    (re.compile(r"^<?sticker omitted>?$", re.I), "sticker"),
    (re.compile(r"^<?(audio|voice message) omitted>?$|^PTT-\S+ \(file attached\)$", re.I), "audio"),
    (re.compile(r"^<?document omitted>?$", re.I), "document"),
    (re.compile(r"^<?media omitted>?$", re.I), "image"),  # Android uses this for any media; photos are the common case
]
FILE_ATTACHED = re.compile(r"^(.+?)\s+\(file attached\)$", re.I)
INVISIBLE = dict.fromkeys(map(ord, "‎‏‪‬  "), " ")


def _when(m, dayfirst: bool) -> dt.datetime:
    a, b, y, hh, mm, ampm = int(m[1]), int(m[2]), int(m[3]), int(m[4]), int(m[5]), m[6]
    day, month = (a, b) if dayfirst else (b, a)
    year = y + 2000 if y < 100 else y
    if ampm:
        hh = hh % 12 + (12 if ampm.lower() == "pm" else 0)
    return dt.datetime(year, month, day, hh, mm)


def _media(body: str) -> tuple[str, str]:
    b = body.strip()
    for pattern, kind in MEDIA:
        if pattern.match(b):
            return kind, ""
    m = FILE_ATTACHED.match(b)
    if m:
        return "document", m.group(1)
    return "text", body


def parse_export(text: str, chat_id: str, dayfirst: bool = True) -> list[dict]:
    """Return messages in the same shape as a connector export, so one door serves both."""
    out: list[dict] = []
    for line in text.translate(INVISIBLE).splitlines():
        m = LINE_A.match(line) or LINE_B.match(line)
        if m:
            try:
                ts = _when(m, dayfirst)
            except ValueError:
                m = None
        if m:
            sender, body = m[7].strip(), m[8]
            kind, body = _media(body)
            digest = hashlib.sha1(f"{chat_id}|{ts.isoformat()}|{sender}|{body}|{len(out)}".encode()).hexdigest()[:20]
            out.append({"id": f"txt_{digest}", "chatId": chat_id, "fromMe": False,
                        "timestamp": ts.isoformat() + "Z", "type": kind, "from": sender,
                        "body": body, "quoted": None})
        elif out and line.strip():
            if out[-1]["type"] == "text":
                out[-1]["body"] += "\n" + line  # continuation of a multi-line message
    return out
