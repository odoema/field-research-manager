import datetime as dt
import pathlib

from fastapi.testclient import TestClient
from sqlalchemy import select

from kumbukumbu import digest, whatsapp_txt
from kumbukumbu.classify import RuleClassifier
from kumbukumbu.db import init_db, session_scope
from kumbukumbu.ingest import ensure_sources, ingest_messages
from kumbukumbu.memory import resolve_conflict
from kumbukumbu.models import Conflict, Fact, Outbox, Person, Source
from kumbukumbu.pipeline import process

CHAT = (pathlib.Path(__file__).parent / "fixtures" / "synthetic_chat.txt").read_text()


def test_parse_export_layouts_and_media():
    msgs = whatsapp_txt.parse_export(CHAT, "g1")
    assert len(msgs) == 11
    assert msgs[2]["body"].endswith("and we start the next one tomorrow")  # multi-line joined
    assert msgs[3]["type"] == "image" and msgs[3]["body"] == ""
    assert msgs[0]["timestamp"] == "2026-12-10T07:00:00Z"  # day first
    assert msgs[-1]["timestamp"] == "2026-12-11T08:15:00Z" and msgs[-1]["from"] == "Worker B"  # iPhone layout
    flipped = whatsapp_txt.parse_export("12/10/2026, 07:00 - A: hi", "g", dayfirst=False)
    assert flipped[0]["timestamp"].startswith("2026-12-10")


def test_parse_is_stable_for_dedup():
    a = whatsapp_txt.parse_export(CHAT, "g1")
    b = whatsapp_txt.parse_export(CHAT, "g1")
    assert [m["id"] for m in a] == [m["id"] for m in b]


def setup_study(tmp_path, settings):
    init_db(f"sqlite:///{tmp_path}/m.db")
    with session_scope() as s:
        s.add(Source(wa_group_id="g1", name="Forum"))
        for name, role, unit in [("Lead One", "pi", ""), ("Tech Lead", "it", ""),
                                 ("Worker A", "field", "12"), ("Worker B", "field", "40")]:
            s.add(Person(wa_id=name, role=role, code=name.split()[-1], unit=unit))
        ingest_messages(s, whatsapp_txt.parse_export(CHAT, "g1"))
        return process(s, RuleClassifier(), settings)


def test_end_to_end_from_text_export(tmp_path, settings):
    stats = setup_study(tmp_path, settings)
    assert stats["processed"] == 11
    with session_scope() as s:
        facts = {f.value: f.status for f in s.scalars(select(Fact).where(Fact.key == "fgd.size"))}
        assert facts == {"8-12": "superseded", "10-12": "agreed"}
        assert len(list(s.scalars(select(Conflict)))) == 1  # worker's 6 to 8 claim


def test_resolve_conflict_manager_decision(tmp_path, settings):
    setup_study(tmp_path, settings)
    with session_scope() as s:
        cid = s.scalar(select(Conflict.id))
        assert resolve_conflict(s, cid, "10-12", "manager") == "resolved"
        assert resolve_conflict(s, cid, "10-12", "manager") == "not open"
    with session_scope() as s:
        assert s.scalar(select(Conflict.status)) == "resolved"
        live = [f for f in s.scalars(select(Fact).where(Fact.key == "fgd.size")) if f.status != "superseded"]
        assert [f.value for f in live] == ["10-12"]


def test_brief_contents(tmp_path, settings):
    setup_study(tmp_path, settings)
    with session_scope() as s:
        text = digest.build(s, dt.datetime(2026, 12, 11, 12, 0))
    assert "Open conflicts (1)" in text and "fgd.size: record says 10-12; another message says 6-8" in text
    assert "theft" not in text or "Incidents (0)" in text  # incident was on the 10th, outside 24h
    assert "No field report for 3 days (1 of 2 units)" in text and "40" in text
    assert "upload (3x): pin an answer" in text


def test_web_mvp_flow(tmp_path, settings, monkeypatch):
    monkeypatch.setenv("KUMBUKUMBU_ADMIN_TOKEN", "secret")
    from kumbukumbu.web import create_app
    init_db(f"sqlite:///{tmp_path}/w.db")
    client = TestClient(create_app())
    auth = ("m", "secret")
    client.post("/sources", data={"name": "Forum", "wa_group_id": "g1"}, auth=auth)
    for name, role in [("Lead One", "pi"), ("Tech Lead", "it"), ("Worker A", "field")]:
        client.post("/people", data={"wa_id": name, "role": role, "code": name[:4]}, auth=auth)
    with session_scope() as s:
        sid = s.scalar(select(Source.id))
    r = client.post("/import", data={"source_id": sid}, files={"file": ("chat.txt", CHAT.encode())}, auth=auth)
    assert r.status_code == 200 and "11 new messages" in r.text
    again = client.post("/import", data={"source_id": sid}, files={"file": ("chat.txt", CHAT.encode())}, auth=auth)
    assert "0 new messages" in again.text and "11 already known" in again.text
    ask = client.post("/ask", data={"q": "How many people in an FGD?"}, auth=auth)
    assert "10-12" in ask.text and "approval queue" in ask.text
    assert "different value (6-8)" in ask.text  # the open claim is disclosed, not hidden
    nope = client.post("/ask", data={"q": "When will payment arrive for allowance?"}, auth=auth)
    assert "no sourced answer" in nope.text
    assert "Daily brief" in client.get("/brief", auth=auth).text
    home = client.get("/", auth=auth).text
    assert "Use 10-12" in home and "Use 6-8" in home
    with session_scope() as s:
        cid = s.scalar(select(Conflict.id))
    assert client.post(f"/conflicts/{cid}/resolve", data={"value": "10-12"}, auth=auth, follow_redirects=False).status_code == 303
    assert "Use 6-8" not in client.get("/", auth=auth).text
    assert client.post("/import", data={"source_id": 999}, files={"file": ("c.txt", b"x")}, auth=auth).status_code == 400


def test_no_duplicate_drafts_and_stale_clarification_retired(tmp_path, settings):
    setup_study(tmp_path, settings)
    with session_scope() as s:
        answers = [o.text for o in s.scalars(select(Outbox).where(Outbox.kind == "answer"))]
        assert len(answers) == len(set(answers))  # three upload questions, one draft
        drafts = [o for o in s.scalars(select(Outbox).where(Outbox.kind == "clarification", Outbox.state == "draft"))]
        assert len(drafts) == 1 and "10-12" in drafts[0].text and "8-12" not in drafts[0].text
        retired = s.scalar(select(Outbox).where(Outbox.kind == "clarification", Outbox.state == "rejected"))
        assert retired is not None and "8-12" in retired.text
