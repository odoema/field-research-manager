"""Voice notes: hear, translate, draft, translate back. Nothing is sent.

The audio is held in memory only. Transcripts are shown to the manager and not
stored; the test scores keep language, length and ratings, never words.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import answer
from .models import Outbox, VoiceCheck, utcnow
from .privacy import is_restricted, redact
from .sunbird import LANGUAGES, SunbirdClient

URL = re.compile(r"https?://[^\s<>\"']+")
RATINGS = ("good", "partly", "wrong")


@dataclass
class Heard:
    language: str
    original: str
    english: str
    kind: str  # voice | text
    seconds: float = 0.0
    trimmed: bool = False
    restricted: bool = False


@dataclass
class Reply:
    english: str
    text: str
    back: str  # the reply translated back, so the manager can check the meaning
    warnings: list[str] = field(default_factory=list)


def understand(client: SunbirdClient, language: str, audio: bytes = b"", typed: str = "") -> Heard:
    if audio:
        t = client.transcribe(audio, language)
        original, kind, seconds, trimmed = redact(t.text), "voice", t.seconds, t.trimmed
    else:
        original, kind, seconds, trimmed = redact(typed.strip()), "text", 0.0, False
    english = redact(client.translate(original, language, "eng"))
    return Heard(language, original, english, kind, seconds, trimmed,
                 is_restricted(original) or is_restricted(english))


def translate_reply(client: SunbirdClient, language: str, english: str) -> Reply:
    english = english.strip()
    if language == "eng":
        return Reply(english, english, english)
    # Links are taken out and put back unchanged: a translated link is a broken link.
    urls = [u.rstrip(".,;:!?)") for u in URL.findall(english)]
    words = english
    for u in urls:
        words = words.replace(u, "", 1)
    lines = [ln.strip() for ln in words.splitlines() if re.search(r"\w", ln)]
    text = client.translate("\n".join(lines), "eng", language) if lines else ""
    back = client.translate(text, language, "eng") if text else ""
    warnings = []
    want, got = (sorted(re.findall(r"\d+", x)) for x in (" ".join(lines), text))
    if want != got:
        warnings.append("The numbers in the translation do not match your English reply. Check them before using it.")
    return Reply(english, "\n".join([text, *urls]).strip(), "\n".join([back, *urls]).strip(), warnings)


def save_draft(s: Session, language: str, reply: Reply, question_en: str) -> Outbox:
    known = answer.compose(s, question_en) if question_en else None
    unchanged = known is not None and _same(known.text, reply.english)
    asked = "" if not question_en or is_restricted(question_en) else f' to "{redact(question_en)[:80]}"'
    row = Outbox(kind="voice_reply", target="manual", text=reply.text,
                 reason=f"{LANGUAGES[language]} reply{asked}. In English: {reply.english}",
                 citations=known.citations if unchanged else [], created_at=utcnow())
    s.add(row)
    s.flush()
    return row


def _same(a: str, b: str) -> bool:
    return " ".join(a.split()) == " ".join(b.split())


def scorecard(s: Session) -> list[dict]:
    out: dict[tuple[str, str], dict] = {}
    for c in s.scalars(select(VoiceCheck)):
        row = out.setdefault((c.language, c.kind), {"language": LANGUAGES.get(c.language, c.language), "kind": c.kind,
                                                   "checked": 0, "heard_good": 0, "meaning_good": 0, "meaning_wrong": 0})
        row["checked"] += 1
        row["heard_good"] += c.heard == "good"
        row["meaning_good"] += c.meaning == "good"
        row["meaning_wrong"] += c.meaning == "wrong"
    return sorted(out.values(), key=lambda r: (-r["checked"], r["language"]))
