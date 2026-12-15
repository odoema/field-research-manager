"""Bring messages in from a connector export (Kaption-style JSON).

The door is strict: a message from a group that is not an enabled Source is
refused and never stored. Text is redacted; media is never kept.
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import Settings
from .db import audit
from .models import Message, Source
from .privacy import is_restricted, redact

QUOTED_ID = re.compile(r"""['"]id['"]\s*:\s*['"]([^'"]+)['"]""")


@dataclass
class IngestResult:
    stored: int = 0
    duplicates: int = 0
    refused: int = 0
    restricted: int = 0


def ensure_sources(s: Session, settings: Settings, project: str = "default") -> None:
    for gid in settings.allowlist:
        if not s.scalar(select(Source).where(Source.wa_group_id == gid)):
            s.add(Source(wa_group_id=gid, project=project))
    s.flush()


def _parse_ts(value: str) -> dt.datetime:
    d = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    return d.astimezone(dt.timezone.utc).replace(tzinfo=None)


def _quoted_id(q) -> str | None:
    if not q:
        return None
    if isinstance(q, dict):
        return q.get("id")
    m = QUOTED_ID.search(str(q))
    return m.group(1) if m else None


def ingest_messages(s: Session, raw_messages: list[dict]) -> IngestResult:
    result = IngestResult()
    sources = {x.wa_group_id: x for x in s.scalars(select(Source).where(Source.enabled.is_(True)))}
    for raw in raw_messages:
        src = sources.get(raw.get("chatId", ""))
        if src is None:
            result.refused += 1
            continue
        mid = raw["id"]
        if s.get(Message, mid):
            result.duplicates += 1
            continue
        body = raw.get("body") or ""
        restricted = is_restricted(body)
        s.add(Message(
            id=mid, source_id=src.id, sender_wa=raw.get("from", ""),
            ts=_parse_ts(raw["timestamp"]), type=raw.get("type", "text"),
            body=redact(body), quoted_id=_quoted_id(raw.get("quoted")),
            restricted=restricted,
        ))
        result.stored += 1
        result.restricted += int(restricted)
    audit(s, "system", "ingest",
          f"stored={result.stored} dup={result.duplicates} refused={result.refused}")
    return result
