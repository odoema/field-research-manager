import json

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from kumbukumbu import sunbird, voice
from kumbukumbu.db import init_db, session_scope
from kumbukumbu.models import Outbox, VoiceCheck
from tests.test_mvp import setup_study

OGG = b"OggS" + b"\0" * 40
AUTH = ("m", "secret")
KEY = "k" * 32


class Fake:
    """Stands in for api.sunbird.ai, using its documented request and response shapes."""
    def __init__(self, heard="Abantu bameka mu FGD?", english="How many people in an FGD?", status=200):
        self.heard, self.english, self.status, self.calls = heard, english, status, []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        assert req.headers["authorization"] == f"Bearer {KEY}"
        self.calls.append((req.url.path, req.content))
        if self.status != 200:
            return httpx.Response(self.status, json={"detail": "x"})
        if req.url.path == "/tasks/audio/transcriptions":
            return httpx.Response(200, json={"audio_transcription": self.heard, "duration_seconds": 4.2, "was_audio_trimmed": False})
        b = json.loads(req.content)
        text = self.english if b["target_language"] == "eng" else "[" + b["target_language"] + "] " + b["text"]
        return httpx.Response(200, json={"status": "COMPLETED", "output": {"translated_text": text}})

    def client(self):
        return sunbird.SunbirdClient(KEY, transport=httpx.MockTransport(self), retry_wait=0)


@pytest.fixture
def web(tmp_path, settings, monkeypatch):
    monkeypatch.setenv("KUMBUKUMBU_ADMIN_TOKEN", "secret")
    monkeypatch.delenv("SUNBIRD_API_KEY", raising=False)
    monkeypatch.setenv("KUMBUKUMBU_SUNBIRD_KEY_FILE", str(tmp_path / "key.txt"))
    setup_study(tmp_path, settings)
    from kumbukumbu.web import create_app
    fake = Fake()
    monkeypatch.setattr(sunbird, "build_client", fake.client)
    return TestClient(create_app()), fake


def post_note(c, **data):
    return c.post("/voice", data={"language": "lug", "agreed": "1", **data},
                  files={"audio": ("PTT-20261228-WA0001 +256700000000.opus", OGG)}, auth=AUTH)


def test_audio_type_goes_by_content():
    assert sunbird.audio_type(OGG) == ("ogg", "audio/ogg")
    assert sunbird.audio_type(b"\0\0\0\x20ftypM4A ")[0] == "m4a"
    assert sunbird.audio_type(b"RIFF\0\0\0\0WAVE")[0] == "wav"
    assert sunbird.audio_type(b"\xff\xfb\x90")[0] == "mp3"
    assert sunbird.audio_type(b"MZ not audio") is None


def test_client_errors_are_plain_and_hide_the_key():
    for status, words in [(401, "refused the key"), (429, "limit"), (503, "starting up"), (500, "error 500")]:
        f = Fake(status=status)
        with pytest.raises(sunbird.SunbirdError, match=words) as e:
            f.client().transcribe(OGG, "lug")
        assert KEY not in str(e.value)
        assert len(f.calls) == (2 if status == 503 else 1)  # retry only while the model loads
    with pytest.raises(sunbird.SunbirdError, match="cannot listen to Alur"):
        Fake().client().transcribe(OGG, "alz")


def test_understand_masks_numbers_before_translating():
    f = Fake(heard="Nkubira ku 0772 123 456", english="Call me on 0772 123 456")
    h = voice.understand(f.client(), "lug", OGG)
    assert "[phone]" in h.original and "[phone]" in h.english
    assert b"0772" not in f.calls[1][1]


def test_reply_keeps_links_and_flags_changed_numbers():
    f = Fake(english="back")
    r = voice.translate_reply(f.client(), "lug", "Upload 3 files here: https://example.org/a?b=1.")
    assert r.text.endswith("https://example.org/a?b=1") and b"example.org" not in f.calls[0][1]
    assert not r.warnings

    class Drops(Fake):
        def __call__(self, req):
            return httpx.Response(200, json={"output": {"translated_text": "no digits"}})
    assert voice.translate_reply(Drops().client(), "lug", "Bring 12 people").warnings


def test_key_is_saved_and_never_shown(web):
    c, _ = web
    assert c.get("/voice").status_code == 401
    assert "Add your Sunbird key" in c.get("/voice", auth=AUTH).text
    assert "does not look like" in c.post("/voice/key", data={"key": "short"}, auth=AUTH).text
    r = c.post("/voice/key", data={"key": f" {KEY}\n"}, auth=AUTH)
    assert "Listen and translate" in r.text and KEY not in r.text
    assert sunbird.load_key() == KEY


def test_full_flow(web):
    c, fake = web
    sunbird.save_key(KEY)
    with session_scope() as s:
        before = len(list(s.scalars(select(Outbox))))
    r = post_note(c)
    assert "Abantu bameka" in r.text and "How many people in an FGD?" in r.text and "10-12" in r.text
    assert b"+256700000000" not in fake.calls[0][1]  # the file name is not passed on
    r = c.post("/voice/reply", data={"language": "lug", "reply": "10-12 people.", "question": "How many people in an FGD?"}, auth=AUTH)
    assert "[lug] 10-12 people." in r.text and "translated back" in r.text and "Nothing has been sent" in r.text
    with session_scope() as s:
        rows = list(s.scalars(select(Outbox).order_by(Outbox.id)))
        assert len(rows) == before + 1
        assert rows[-1].state == "draft" and rows[-1].kind == "voice_reply" and "In English: 10-12 people." in rows[-1].reason
        assert rows[-1].citations == []  # an edited reply does not borrow the record's sources
    c.post("/voice/check", data={"language": "lug", "kind": "voice", "heard": "good", "meaning": "partly", "seconds": 4.2}, auth=AUTH)
    assert "Luganda" in c.get("/voice", auth=AUTH).text
    with session_scope() as s:
        assert s.scalar(select(VoiceCheck)).meaning == "partly"


def test_money_gets_no_draft_and_text_only_languages_work(web):
    c, fake = web
    sunbird.save_key(KEY)
    fake.english = "When will the FGD allowance be paid?"
    r = post_note(c)
    assert "mentions money" in r.text and "10-12" not in r.text
    fake.english = "How many people in an FGD?"
    r = c.post("/voice", data={"language": "alz", "agreed": "1", "typed": "FGD <script>"}, auth=AUTH)
    assert "Alur message" in r.text and "<script>" not in r.text and "10-12" in r.text
    assert "cannot listen to Alur" in post_note(c, language="alz").text
    assert "Tick the box" in c.post("/voice", data={"language": "lug", "typed": "x"}, auth=AUTH).text
    assert "Choose a voice note" in c.post("/voice", data={"language": "lug", "agreed": "1"}, auth=AUTH).text
    assert c.post("/voice", data={"language": "zzz", "agreed": "1", "typed": "x"}, auth=AUTH).status_code == 400
