"""Daily brief for the study manager. Plain text, sourced, short."""
from __future__ import annotations

import datetime as dt

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import checks
from .memory import current_fact
from .models import Conflict, Fact, Incident, Instruction, Item, Outbox, Person


def roster_units(s: Session) -> list[str]:
    return sorted({p.unit for p in s.scalars(select(Person).where(Person.role == "field")) if p.unit})


def build(s: Session, as_of: dt.datetime, hours: int = 24) -> str:
    since = as_of - dt.timedelta(hours=hours)
    lines = [f"Brief for {as_of:%a %d %b %Y}", ""]

    new_inst = list(s.scalars(select(Instruction).where(Instruction.effective_at >= since)))
    lines.append(f"New instructions ({len(new_inst)})")
    lines += [f"  - [{i.issued_by_role}] {i.text[:140]}" for i in new_inst] or ["  none"]

    changed = list(s.scalars(select(Fact).where(Fact.created_at >= since)))
    lines += ["", f"Rule changes ({len(changed)})"]
    lines += [f"  - {f.key} = {f.value} ({f.status}, {f.authority_role})" for f in changed] or ["  none"]

    conflicts = checks.open_conflicts(s)
    lines += ["", f"Open conflicts ({len(conflicts)})"]
    for c in conflicts:
        f = current_fact(s, c.key) or s.get(Fact, c.fact_id)
        lines.append(f"  - {c.key}: record says {f.value}; another message says {c.other_value} ({c.kind})")
    if not conflicts:
        lines.append("  none")

    incidents = list(s.scalars(select(Incident).where(Incident.ts >= since)))
    lines += ["", f"Incidents ({len(incidents)})"]
    lines += [f"  - {i.kind}" + (f" in unit {i.unit}" if i.unit else "") for i in incidents] or ["  none"]

    units = roster_units(s)
    quiet = checks.silent_units(s, units, as_of, days=3) if units else []
    lines += ["", f"No field report for 3 days ({len(quiet)} of {len(units)} units)"]
    lines += ["  " + ", ".join(quiet)] if quiet else ["  none"]

    pins = [p for p in checks.pinned_candidates(s) if p["answerable"]]
    lines += ["", "Questions asked 3+ times that the record can answer"]
    lines += [f"  - {p['topic']} ({p['asked']}x): pin an answer" for p in pins] or ["  none"]

    drafts = s.query(Outbox).filter(Outbox.state == "draft").count()
    review = s.query(Item).filter(Item.status == "review").count()
    lines += ["", f"Waiting for you: {drafts} drafts, {review} messages to review"]
    return "\n".join(lines)
