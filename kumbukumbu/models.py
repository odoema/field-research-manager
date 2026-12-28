"""Project memory. One table per kind of fact; nothing is overwritten.

A change adds a row that points at the row it replaces (`replaces_id`), so the
history of every rule stays readable.
"""
from __future__ import annotations

import datetime as dt
from typing import Optional

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class Source(Base):
    """A WhatsApp group the system may read. Not on this list = never read."""
    __tablename__ = "sources"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    wa_group_id: Mapped[str] = mapped_column(String(120), unique=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    project: Mapped[str] = mapped_column(String(100), default="default")
    mode: Mapped[str] = mapped_column(String(20), default="read")  # read | draft
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    notice_posted: Mapped[bool] = mapped_column(Boolean, default=False)


class Person(Base):
    """A person in a project role. Reports to outsiders use `code`, never the name."""
    __tablename__ = "people"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    wa_id: Mapped[str] = mapped_column(String(80), unique=True)
    code: Mapped[str] = mapped_column(String(40), default="")
    role: Mapped[str] = mapped_column(String(30), default="field")  # pi|it|finance|data_lead|field|other
    display_name: Mapped[str] = mapped_column(String(200), default="")
    unit: Mapped[str] = mapped_column(String(80), default="")


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[str] = mapped_column(String(200), primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"))
    sender_wa: Mapped[str] = mapped_column(String(80), default="")
    ts: Mapped[dt.datetime] = mapped_column(DateTime)
    type: Mapped[str] = mapped_column(String(30), default="text")
    body: Mapped[str] = mapped_column(Text, default="")  # redacted text; media is never stored
    quoted_id: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    restricted: Mapped[bool] = mapped_column(Boolean, default=False)  # money talk etc.
    processed: Mapped[bool] = mapped_column(Boolean, default=False)


class Item(Base):
    """What the system extracted from one message. This is what it reasons over."""
    __tablename__ = "items"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    message_id: Mapped[str] = mapped_column(ForeignKey("messages.id"), unique=True)
    category: Mapped[str] = mapped_column(String(30))
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    summary: Mapped[str] = mapped_column(Text, default="")
    topic: Mapped[str] = mapped_column(String(80), default="")
    unit: Mapped[str] = mapped_column(String(80), default="")
    district: Mapped[str] = mapped_column(String(80), default="")
    status: Mapped[str] = mapped_column(String(20), default="filed")  # filed | review
    extras: Mapped[dict] = mapped_column(JSON, default=dict)
    ts: Mapped[dt.datetime] = mapped_column(DateTime)


class Instruction(Base):
    __tablename__ = "instructions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    message_id: Mapped[str] = mapped_column(ForeignKey("messages.id"))
    text: Mapped[str] = mapped_column(Text)
    topic: Mapped[str] = mapped_column(String(80), default="")
    issued_by_role: Mapped[str] = mapped_column(String(30), default="")
    effective_at: Mapped[dt.datetime] = mapped_column(DateTime)
    scope: Mapped[str] = mapped_column(String(80), default="all")
    replaces_id: Mapped[Optional[int]] = mapped_column(ForeignKey("instructions.id"), nullable=True)


class Fact(Base):
    """A number or definition the study depends on, e.g. fgd.size = 8-12."""
    __tablename__ = "facts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(80))
    value: Mapped[str] = mapped_column(String(200))
    message_id: Mapped[str] = mapped_column(ForeignKey("messages.id"))
    authority_role: Mapped[str] = mapped_column(String(30), default="")
    status: Mapped[str] = mapped_column(String(20), default="agreed")  # agreed|disputed|superseded
    replaces_id: Mapped[Optional[int]] = mapped_column(ForeignKey("facts.id"), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime)


class Conflict(Base):
    """Two values for one rule. The system shows both and never picks a winner."""
    __tablename__ = "conflicts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(30))  # authority | claim
    fact_id: Mapped[int] = mapped_column(ForeignKey("facts.id"))
    other_message_id: Mapped[str] = mapped_column(ForeignKey("messages.id"))
    other_value: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | resolved
    created_at: Mapped[dt.datetime] = mapped_column(DateTime)


class Link(Base):
    __tablename__ = "links"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    url: Mapped[str] = mapped_column(String(500), unique=True)
    purpose: Mapped[str] = mapped_column(String(200), default="")
    message_id: Mapped[str] = mapped_column(ForeignKey("messages.id"))
    first_seen: Mapped[dt.datetime] = mapped_column(DateTime)
    last_seen: Mapped[dt.datetime] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(20), default="working")  # working | broken


class Document(Base):
    __tablename__ = "documents"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    message_id: Mapped[str] = mapped_column(ForeignKey("messages.id"))
    name: Mapped[str] = mapped_column(String(300), default="")
    kind: Mapped[str] = mapped_column(String(40), default="")
    version: Mapped[int] = mapped_column(Integer, default=1)
    text: Mapped[str] = mapped_column(Text, default="")


class Incident(Base):
    __tablename__ = "incidents"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    message_id: Mapped[str] = mapped_column(ForeignKey("messages.id"))
    kind: Mapped[str] = mapped_column(String(60))
    unit: Mapped[str] = mapped_column(String(80), default="")
    resolved: Mapped[bool] = mapped_column(Boolean, default=False)
    ts: Mapped[dt.datetime] = mapped_column(DateTime)


class Question(Base):
    __tablename__ = "questions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    message_id: Mapped[str] = mapped_column(ForeignKey("messages.id"), unique=True)
    text: Mapped[str] = mapped_column(Text)
    topic: Mapped[str] = mapped_column(String(80), default="")
    answered: Mapped[bool] = mapped_column(Boolean, default=False)
    ts: Mapped[dt.datetime] = mapped_column(DateTime)


class Outbox(Base):
    """The only way out. Every row starts as a draft and needs a person."""
    __tablename__ = "outbox"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(30))  # answer | chaser | digest | clarification
    target: Mapped[str] = mapped_column(String(120), default="")
    text: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text, default="")
    citations: Mapped[list] = mapped_column(JSON, default=list)
    state: Mapped[str] = mapped_column(String(20), default="draft")  # draft|approved|rejected|sent
    approver: Mapped[str] = mapped_column(String(80), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime)
    decided_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)


class VoiceCheck(Base):
    """A fluent speaker's score for one translated message. Never holds the words."""
    __tablename__ = "voice_checks"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    language: Mapped[str] = mapped_column(String(10))
    kind: Mapped[str] = mapped_column(String(10))  # voice | text
    seconds: Mapped[float] = mapped_column(Float, default=0.0)
    heard: Mapped[str] = mapped_column(String(10), default="")  # good | partly | wrong
    meaning: Mapped[str] = mapped_column(String(10))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime)


class Audit(Base):
    __tablename__ = "audit"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[dt.datetime] = mapped_column(DateTime)
    actor: Mapped[str] = mapped_column(String(80))
    action: Mapped[str] = mapped_column(String(60))
    detail: Mapped[str] = mapped_column(Text, default="")


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[str] = mapped_column(String(200), default="")
