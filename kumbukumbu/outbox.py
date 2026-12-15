"""The approval gate. The outbox is the only way anything leaves the system."""
from __future__ import annotations

from typing import Protocol

from sqlalchemy.orm import Session

from .config import Settings
from .db import audit
from .models import Outbox, Setting, utcnow


class SendRefused(Exception):
    pass


class Sender(Protocol):
    def send(self, target: str, text: str) -> None: ...


class DryRunSender:
    """Default sender: records what would be sent. A real sender (for example a
    connector or the WhatsApp Business API) plugs in here."""
    def __init__(self):
        self.sent: list[tuple[str, str]] = []

    def send(self, target: str, text: str) -> None:
        self.sent.append((target, text))


def is_paused(s: Session) -> bool:
    row = s.get(Setting, "paused")
    return bool(row and row.value == "1")


def set_paused(s: Session, paused: bool, actor: str) -> None:
    row = s.get(Setting, "paused") or Setting(key="paused")
    row.value = "1" if paused else "0"
    s.merge(row)
    audit(s, actor, "pause" if paused else "resume")


def approve(s: Session, outbox_id: int, approver: str, edited_text: str | None = None) -> Outbox:
    row = s.get(Outbox, outbox_id)
    if row is None or row.state != "draft":
        raise SendRefused("only a draft can be approved")
    if edited_text:
        row.text = edited_text
    row.state, row.approver, row.decided_at = "approved", approver, utcnow()
    audit(s, approver, "approve", str(outbox_id))
    return row


def reject(s: Session, outbox_id: int, approver: str) -> Outbox:
    row = s.get(Outbox, outbox_id)
    if row is None or row.state != "draft":
        raise SendRefused("only a draft can be rejected")
    row.state, row.approver, row.decided_at = "rejected", approver, utcnow()
    audit(s, approver, "reject", str(outbox_id))
    return row


def send(s: Session, outbox_id: int, sender: Sender, settings: Settings) -> Outbox:
    row = s.get(Outbox, outbox_id)
    if row is None or row.state != "approved":
        raise SendRefused("not approved")
    if settings.sending != "on":
        raise SendRefused("sending is switched off")
    if is_paused(s):
        raise SendRefused("kill switch is on")
    sender.send(row.target, row.text)
    row.state = "sent"
    audit(s, row.approver, "send", str(outbox_id))
    return row
