"""File a classified message into project memory, with authority rules.

Who may set a rule is decided by role, not by who spoke last:
- a role with authority over a key sets or changes it;
- the same role changing its own rule supersedes it (history kept);
- two different authorities disagreeing makes a conflict, and nobody wins
  until a person decides;
- anyone else stating a different value (for example quoting a form) is a
  claim: it opens a conflict and a draft clarification, never a rule.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from .classify import Classification
from .models import (Conflict, Document, Fact, Incident, Instruction, Item, Link,
                     Message, Outbox, Person, Question, utcnow)

AUTHORITY: dict[str, list[str]] = {
    "pi": ["*"],
    "it": ["upload.", "link."],
    "data_lead": ["code."],
    "finance": ["pay."],
}


def role_of(s: Session, wa_id: str) -> str:
    p = s.scalar(select(Person).where(Person.wa_id == wa_id))
    return p.role if p else "other"


def has_authority(role: str, key: str) -> bool:
    prefixes = AUTHORITY.get(role, [])
    return "*" in prefixes or any(key.startswith(p) for p in prefixes)


def current_fact(s: Session, key: str) -> Fact | None:
    return s.scalar(select(Fact).where(Fact.key == key, Fact.status != "superseded")
                    .order_by(Fact.id.desc()))


def _clarification(s: Session, msg: Message, fact: Fact, claimed: str) -> None:
    text = (f"Quick check: the study rule for {fact.key} is {fact.value} "
            f"(set on {fact.created_at:%d %b %Y}). A different value, {claimed}, was mentioned. "
            f"Please use {fact.value} unless the study lead says otherwise.")
    s.add(Outbox(kind="clarification", target=f"source:{msg.source_id}", text=text,
                 reason=f"claim contradicts {fact.key}", created_at=utcnow(),
                 citations=[{"message_id": fact.message_id, "role": fact.authority_role,
                             "date": f"{fact.created_at:%Y-%m-%d}"}]))


def _refresh_clarifications(s: Session, key: str, fact: Fact) -> None:
    """A rule changed: old draft clarifications quote a stale value, so retire them and
    redraft one per open claim against the new value."""
    for o in s.scalars(select(Outbox).where(Outbox.kind == "clarification", Outbox.state == "draft",
                                            Outbox.reason == f"claim contradicts {key}")):
        o.state, o.approver, o.decided_at = "rejected", "system: rule changed", utcnow()
    for c in s.scalars(select(Conflict).where(Conflict.key == key, Conflict.kind == "claim", Conflict.status == "open")):
        msg = s.get(Message, c.other_message_id)
        if msg is not None:
            _clarification(s, msg, fact, c.other_value)


def file_fact(s: Session, msg: Message, role: str, key: str, value: str) -> str:
    """Returns what happened: new | same | superseded | disputed | claim | unverified."""
    cur = current_fact(s, key)
    if not has_authority(role, key):
        if cur is None:
            return "unverified"
        if cur.value != value:
            s.add(Conflict(key=key, kind="claim", fact_id=cur.id, other_message_id=msg.id,
                           other_value=value, created_at=utcnow()))
            _clarification(s, msg, cur, value)
            return "claim"
        return "same"
    if cur is None:
        s.add(Fact(key=key, value=value, message_id=msg.id, authority_role=role, created_at=msg.ts))
        return "new"
    if cur.value == value:
        return "same"
    if cur.authority_role == role:
        cur.status = "superseded"
        s.flush()
        new = Fact(key=key, value=value, message_id=msg.id, authority_role=role,
                   replaces_id=cur.id, created_at=msg.ts)
        s.add(new)
        s.flush()
        _refresh_clarifications(s, key, new)
        return "superseded"
    cur.status = "disputed"
    new = Fact(key=key, value=value, message_id=msg.id, authority_role=role,
               status="disputed", created_at=msg.ts)
    s.add(new)
    s.flush()
    s.add(Conflict(key=key, kind="authority", fact_id=cur.id, other_message_id=msg.id,
                   other_value=value, created_at=utcnow()))
    return "disputed"


def file_links(s: Session, msg: Message, links: list[tuple[str, str]]) -> None:
    for url, purpose in links:
        existing = s.scalar(select(Link).where(Link.url == url))
        if existing:
            existing.last_seen = msg.ts
            if purpose and not existing.purpose:
                existing.purpose = purpose
        else:
            s.add(Link(url=url, purpose=purpose, message_id=msg.id,
                       first_seen=msg.ts, last_seen=msg.ts))


def file_item(s: Session, msg: Message, cls: Classification, threshold: float) -> Item:
    role = role_of(s, msg.sender_wa)
    review = cls.confidence < threshold
    item = Item(message_id=msg.id, category=cls.category, confidence=cls.confidence,
                summary=cls.summary, topic=cls.topic, unit=cls.unit, district=cls.district,
                status="review" if review else "filed", ts=msg.ts,
                extras={"role": role})
    s.add(item)
    file_links(s, msg, cls.links)  # a link is a link whatever the message was about
    if review:
        return item
    if cls.category == "rule" and cls.rule:
        outcome = file_fact(s, msg, role, *cls.rule)
        item.extras = {**item.extras, "fact_outcome": outcome}
        if outcome in ("claim", "unverified"):
            item.status = "review"
    elif cls.category == "instruction":
        prev = s.scalar(select(Instruction).where(Instruction.topic == cls.topic,
                                                  Instruction.issued_by_role == role,
                                                  Instruction.topic != "")
                        .order_by(Instruction.id.desc()))
        s.add(Instruction(message_id=msg.id, text=msg.body, topic=cls.topic, issued_by_role=role,
                          effective_at=msg.ts, replaces_id=prev.id if prev else None))
    elif cls.category == "question":
        s.add(Question(message_id=msg.id, text=msg.body, topic=cls.topic, ts=msg.ts))
    elif cls.category == "incident":
        s.add(Incident(message_id=msg.id, kind=cls.incident_kind or "other", unit=cls.unit, ts=msg.ts))
    if msg.type == "document":
        s.add(Document(message_id=msg.id, name=msg.body[:300], kind="file"))
    return item


def resolve_conflict(s: Session, conflict_id: int, chosen_value: str, actor: str) -> str:
    """A person decides. The chosen value becomes the agreed rule; the rest are superseded."""
    from .db import audit
    c = s.get(Conflict, conflict_id)
    if c is None or c.status != "open":
        return "not open"
    live = list(s.scalars(select(Fact).where(Fact.key == c.key, Fact.status != "superseded")))
    winner = next((f for f in live if f.value == chosen_value), None)
    for f in live:
        if f is not winner:
            f.status = "superseded"
    if winner is None:
        s.flush()
        s.add(Fact(key=c.key, value=chosen_value, message_id=c.other_message_id,
                   authority_role="manager-decision", replaces_id=live[0].id if live else None,
                   created_at=utcnow()))
    else:
        winner.status = "agreed"
    for other in s.scalars(select(Conflict).where(Conflict.key == c.key, Conflict.status == "open")):
        other.status = "resolved"
    audit(s, actor, "resolve", f"{c.key}={chosen_value}")
    return "resolved"
