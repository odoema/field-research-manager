"""Checks that watch the record: conflicts, silent units, repeat questions."""
from __future__ import annotations

import datetime as dt

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import Conflict, Fact, Item, Link, Question


def open_conflicts(s: Session) -> list[Conflict]:
    return list(s.scalars(select(Conflict).where(Conflict.status == "open")))


def silent_units(s: Session, roster_units: list[str], as_of: dt.datetime, days: int = 3) -> list[str]:
    """Units with no field report in the last `days` days."""
    cutoff = as_of - dt.timedelta(days=days)
    seen = {u for (u,) in s.execute(
        select(Item.unit).where(Item.category == "field_report", Item.unit != "", Item.ts >= cutoff))}
    return [u for u in roster_units if u not in seen]


def repeat_questions(s: Session, min_count: int = 3) -> list[tuple[str, int]]:
    """Topics asked about at least `min_count` times: the answer should be pinned."""
    rows = s.execute(select(Question.topic, func.count()).where(Question.topic != "")
                     .group_by(Question.topic)).all()
    return sorted([(t, n) for t, n in rows if n >= min_count], key=lambda x: -x[1])


def pinned_candidates(s: Session, min_count: int = 3) -> list[dict]:
    """Repeat questions that the record can already answer."""
    out = []
    for topic, n in repeat_questions(s, min_count):
        has_fact = s.scalar(select(func.count()).select_from(Fact).where(
            Fact.key.like(f"{topic}.%"), Fact.status != "superseded"))
        has_link = s.scalar(select(func.count()).select_from(Link).where(Link.purpose.contains(topic)))
        out.append({"topic": topic, "asked": n, "answerable": bool(has_fact or has_link)})
    return out
