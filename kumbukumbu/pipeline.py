"""Process unprocessed messages: classify, file, draft answers."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from .answer import draft_answers
from .classify import Classification, Classifier
from .config import Settings
from .db import audit
from .memory import file_item, role_of
from .models import Item, Message


def process(s: Session, classifier: Classifier, settings: Settings) -> dict:
    stats = {"processed": 0, "review": 0, "restricted": 0, "drafts": 0}
    pending = s.scalars(select(Message).where(Message.processed.is_(False)).order_by(Message.ts))
    for msg in list(pending):
        if msg.restricted:
            # Money talk: kept for the manager only, never sent to a model, never answered.
            s.add(Item(message_id=msg.id, category="money", confidence=1.0, status="filed",
                       summary="[restricted]", ts=msg.ts, extras={}))
            stats["restricted"] += 1
        else:
            cls: Classification = classifier.classify(msg.body, msg.type, role_of(s, msg.sender_wa))
            item = file_item(s, msg, cls, settings.review_threshold)
            stats["review"] += int(item.status == "review")
        msg.processed = True
        stats["processed"] += 1
        s.flush()
    stats["drafts"] = draft_answers(s)
    audit(s, "system", "process", str(stats))
    return stats
