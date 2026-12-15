"""Answer a question from the record, with citations. Drafts only."""
from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import glossary
from .models import Conflict, Fact, Instruction, Link, Message, Outbox, Question, utcnow
from .privacy import is_restricted


@dataclass
class Draft:
    text: str
    citations: list[dict] = field(default_factory=list)


def _cite(s: Session, message_id: str, role: str = "") -> dict:
    m = s.get(Message, message_id)
    return {"message_id": message_id, "role": role, "date": f"{m.ts:%Y-%m-%d}" if m else ""}


def compose(s: Session, question_text: str) -> Draft | None:
    if is_restricted(question_text):
        return None  # pay and money questions are never answered by the system
    topic = glossary.topic_of(question_text)
    if not topic:
        return None
    lines, cites = [], []
    for f in s.scalars(select(Fact).where(Fact.key.like(f"{topic}.%"), Fact.status != "superseded")):
        label = f.key.split(".", 1)[1]
        lines.append(f"{topic.upper()} {label}: {f.value} (set by {f.authority_role or 'a lead'} on {f.created_at:%d %b %Y}).")
        cites.append(_cite(s, f.message_id, f.authority_role))
        for c in s.scalars(select(Conflict).where(Conflict.key == f.key, Conflict.status == "open")):
            lines.append(f"Note: a different value ({c.other_value}) was also mentioned; the study lead has not yet decided.")
    inst = s.scalar(select(Instruction).where(Instruction.topic == topic).order_by(Instruction.id.desc()))
    if inst:
        lines.append(f"Latest instruction on {topic.upper()} ({inst.effective_at:%d %b %Y}): {inst.text[:200]}")
        cites.append(_cite(s, inst.message_id, inst.issued_by_role))
    for link in s.scalars(select(Link).where(Link.purpose.contains(topic) | Link.purpose.contains(
            {"upload": "upload", "consent": "consent", "costing": "costing"}.get(topic, topic)))):
        lines.append(f"{link.purpose.capitalize()} link: {link.url}")
        cites.append(_cite(s, link.message_id))
    if not lines:
        return None
    return Draft("\n".join(lines), cites)


def draft_answers(s: Session) -> int:
    """Create an outbox draft for each unanswered question the record can answer."""
    made = 0
    for q in s.scalars(select(Question).where(Question.answered.is_(False))):
        d = compose(s, q.text)
        if d is None:
            continue
        dup = s.scalar(select(Outbox.id).where(Outbox.kind == "answer", Outbox.state == "draft", Outbox.text == d.text))
        if dup:  # the same answer is already waiting: one draft is enough
            q.answered = True
            continue
        s.add(Outbox(kind="answer", target=f"reply:{q.message_id}", text=d.text,
                     reason=f"answers question {q.message_id}", citations=d.citations,
                     created_at=utcnow()))
        q.answered = True
        made += 1
    return made
