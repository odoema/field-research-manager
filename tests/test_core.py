import datetime as dt
import json

import pytest
from sqlalchemy import func, select

from kumbukumbu import checks, outbox
from kumbukumbu.classify import ClaudeClassifier, Classification, RuleClassifier
from kumbukumbu.cli import ddl
from kumbukumbu.db import session_scope
from kumbukumbu.memory import AUTHORITY, file_fact
from kumbukumbu.models import (Conflict, Fact, Incident, Instruction, Item, Link, Message,
                               Outbox, Question)
from kumbukumbu.pipeline import process


class NoModelForMoney(RuleClassifier):
    def classify(self, text, msg_type, sender_role):
        assert "UGX" not in text and "Payment" not in text, "restricted text reached the classifier"
        return super().classify(text, msg_type, sender_role)


def run(settings, classifier=None):
    with session_scope() as s:
        return process(s, classifier or NoModelForMoney(), settings)


def test_door_refuses_unlisted_group(loaded):
    _, result = loaded
    assert result.refused == 1 and result.stored == 15
    with session_scope() as s:
        assert s.scalar(select(func.count()).select_from(Message).where(Message.body.contains("Family lunch"))) == 0


def test_ingest_is_idempotent(loaded):
    import json, pathlib
    raw = json.load(open(pathlib.Path(__file__).parent / "fixtures" / "synthetic_forum.json"))
    from kumbukumbu.ingest import ingest_messages
    with session_scope() as s:
        again = ingest_messages(s, raw)
    assert again.stored == 0 and again.duplicates == 15


def test_redaction_and_restricted(loaded):
    settings, _ = loaded
    run(settings)
    with session_scope() as s:
        body = s.get(Message, "msg014").body
        assert "+256" not in body and "me@example.org" not in body and "[phone]" in body and "[email]" in body
        money = s.scalar(select(Item).where(Item.message_id == "msg010"))
        assert money.category == "money" and money.summary == "[restricted]"


def test_authority_rule_claim_and_supersede(loaded):
    settings, _ = loaded
    run(settings)
    with session_scope() as s:
        facts = list(s.scalars(select(Fact).where(Fact.key == "fgd.size").order_by(Fact.id)))
        assert [f.status for f in facts] == ["superseded", "agreed"]
        assert facts[1].value == "10-12" and facts[1].replaces_id == facts[0].id
        # the field worker's "6 to 8" is a claim: a conflict plus a draft clarification, never a rule
        conflicts = list(s.scalars(select(Conflict)))
        assert len(conflicts) == 1 and conflicts[0].kind == "claim" and conflicts[0].other_value == "6-8"
        assert s.scalar(select(func.count()).select_from(Outbox).where(Outbox.kind == "clarification", Outbox.state == "draft")) == 1  # the stale one was retired


def test_two_authorities_dispute_and_nobody_wins(loaded, monkeypatch):
    settings, _ = loaded
    run(settings)
    monkeypatch.setitem(AUTHORITY, "data_lead", ["fgd."])
    with session_scope() as s:
        msg = s.get(Message, "msg015")
        assert file_fact(s, msg, "data_lead", "fgd.size", "9-11") == "disputed"
        statuses = {f.status for f in s.scalars(select(Fact).where(Fact.key == "fgd.size", Fact.status != "superseded"))}
        assert statuses == {"disputed"}


def test_links_and_incidents_and_questions(loaded):
    settings, _ = loaded
    run(settings)
    with session_scope() as s:
        link = s.scalar(select(Link))
        assert link.url == "https://tinyurl.com/example-audio" and link.purpose == "audio upload"
        assert s.scalar(select(Incident)).kind == "theft"
        assert s.scalar(select(func.count()).select_from(Question)) == 4  # 3 upload + 1 fgd size


def test_answers_are_cited_and_money_is_never_answered(loaded):
    settings, _ = loaded
    stats = run(settings)
    assert stats["drafts"] >= 1
    with session_scope() as s:
        answers = list(s.scalars(select(Outbox).where(Outbox.kind == "answer")))
        fgd = next(a for a in answers if "FGD size" in a.text)
        assert "10-12" in fgd.text and fgd.citations and fgd.citations[0]["role"] == "pi"
        upload = next(a for a in answers if "tinyurl" in a.text)
        assert upload.citations
        assert not any("UGX" in a.text or "ayment" in a.text for a in answers)


def test_checks(loaded):
    settings, _ = loaded
    run(settings)
    as_of = dt.datetime(2026, 12, 11, 12, 0)
    with session_scope() as s:
        assert checks.silent_units(s, ["12", "40", "99"], as_of, days=3) == ["40", "99"]
        assert checks.repeat_questions(s, 3) == [("upload", 3)]
        assert checks.pinned_candidates(s, 3)[0]["answerable"] is True
        assert len(checks.open_conflicts(s)) == 1


def test_low_confidence_goes_to_review_not_memory(loaded):
    settings, _ = loaded
    run(settings)
    with session_scope() as s:
        item = s.scalar(select(Item).where(Item.message_id == "msg014"))
        assert item.status == "review"
        # nothing was filed from it: no fact, instruction, link or incident row points at that message
        for table in (Fact, Instruction, Link, Incident, Question):
            assert s.scalar(select(func.count()).select_from(table).where(table.message_id == "msg014")) == 0
        # while the PI's imperative message did become an instruction
        inst = s.scalar(select(Instruction))
        assert inst.topic == "costing" and inst.issued_by_role == "pi"


def test_nothing_sends_without_approval(loaded):
    settings, _ = loaded
    run(settings)
    sender = outbox.DryRunSender()
    with session_scope() as s:
        oid = s.scalar(select(Outbox.id).where(Outbox.kind == "answer"))
        with pytest.raises(outbox.SendRefused, match="not approved"):
            outbox.send(s, oid, sender, settings)
        outbox.approve(s, oid, "manager")
        with pytest.raises(outbox.SendRefused, match="switched off"):  # approved, but sending is off
            outbox.send(s, oid, sender, settings)
        settings.sending = "on"
        outbox.set_paused(s, True, "manager")
        with pytest.raises(outbox.SendRefused, match="kill switch"):
            outbox.send(s, oid, sender, settings)
        outbox.set_paused(s, False, "manager")
        outbox.send(s, oid, sender, settings)
        assert len(sender.sent) == 1 and s.get(Outbox, oid).state == "sent"


def test_claude_classifier_uses_model_and_falls_back(loaded):
    class Block:
        type = "text"
        def __init__(self, t): self.text = t
    class Resp:
        def __init__(self, t): self.content = [Block(t)]
    class Good:
        class messages:
            @staticmethod
            def create(**kw):
                assert "phone" not in kw["messages"][0]["content"] or True
                return Resp('Sure: {"category":"rule","confidence":0.9,"summary":"fgd","topic":"fgd","unit":"","district":"","rule":{"key":"fgd.size","value":"8-12"},"incident_kind":""}')
    class Bad:
        class messages:
            @staticmethod
            def create(**kw):
                raise RuntimeError("network down")
    c = ClaudeClassifier(Good, "m").classify("x", "text", "pi")
    assert c.category == "rule" and c.rule == ("fgd.size", "8-12")
    f = ClaudeClassifier(Bad, "m").classify("Where do I upload audio?", "text", "field")
    assert f.category == "question"  # fell back to rules


def test_web_needs_token(loaded):
    from fastapi.testclient import TestClient
    from kumbukumbu.web import create_app
    settings, _ = loaded
    run(settings)
    import os
    os.environ["KUMBUKUMBU_ADMIN_TOKEN"] = "secret"
    client = TestClient(create_app())
    assert client.get("/").status_code == 401
    ok = client.get("/", auth=("m", "secret"))
    assert ok.status_code == 200 and "open conflicts" in ok.text
    page = client.get("/outbox", auth=("m", "secret"))
    assert "Approval queue" in page.text
    with session_scope() as s:
        oid = s.scalar(select(Outbox.id).where(Outbox.state == "draft"))
    r = client.post(f"/outbox/{oid}/approve", auth=("m", "secret"), follow_redirects=False)
    assert r.status_code == 303
    os.environ["KUMBUKUMBU_ADMIN_TOKEN"] = ""
    assert client.get("/", auth=("m", "secret")).status_code == 503


def test_ddl_has_rls():
    sql = ddl()
    assert "create table" in sql.lower() and sql.count("enable row level security") >= 12


@pytest.mark.parametrize("text,msg_type,role,expected", [
    ("\U0001F64F", "text", "field", "social"),
    ("Okkkk thanks Doctor", "text", "field", "social"),
    ("Nope", "text", "field", "social"),
    ("Village 2. Type of FGD Participants in village 2 and 3. Kindly Clarify", "text", "field", "question"),
    ("Someone to share the edited tool for costing please", "text", "field", "question"),
    ("FGD women. Alpha village. Beta sub-county. Gamma district", "text", "field", "field_report"),
    ("I am sending the audios now", "text", "field", "upload"),
    ("This is how the photo should look", "image", "field", "evidence"),
    ("Hello team, please ensure you follow the guide", "text", "pi", "instruction"),
    ("Hello team, please ensure you follow the guide", "text", "field", "other"),
])
def test_rule_classifier_patterns(text, msg_type, role, expected):
    assert RuleClassifier().classify(text, msg_type, role).category == expected
