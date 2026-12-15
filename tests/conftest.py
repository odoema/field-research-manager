import json
import pathlib

import pytest

from kumbukumbu.config import Settings
from kumbukumbu.db import init_db, session_scope
from kumbukumbu.ingest import ensure_sources, ingest_messages
from kumbukumbu.models import Person

FIX = pathlib.Path(__file__).parent / "fixtures"
GROUP = "synthetic-study@g.us"


@pytest.fixture
def settings():
    return Settings(database_url="", allowlist=[GROUP], admin_token="secret", anthropic_key="")


@pytest.fixture
def db(tmp_path, settings):
    init_db(f"sqlite:///{tmp_path}/t.db")
    with session_scope() as s:
        ensure_sources(s, settings)
        for row in json.load(open(FIX / "synthetic_people.json")):
            s.add(Person(**row))
    return settings


@pytest.fixture
def loaded(db):
    raw = json.load(open(FIX / "synthetic_forum.json"))
    with session_scope() as s:
        result = ingest_messages(s, raw)
    return db, result
